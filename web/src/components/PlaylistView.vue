<script setup lang="ts">
import { computed, ref } from "vue";

import type { AssetRecord, Pattern, PlaylistItem, PlaylistLane } from "../lib/api";
import { snapBeat } from "../lib/audio/pianoRollUtils";
import { stepCountToBeats } from "../lib/audio/scheduler";
import { type StarterSample, useDawStore } from "../stores/daw";
import { useTimelineStore } from "../stores/timeline";
import { useWorkspaceStore } from "../stores/workspace";
import AutomationClipOverlay from "./AutomationClipOverlay.vue";
import StudioTimeline from "./StudioTimeline.vue";

const daw = useDawStore();
const timeline = useTimelineStore();
const workspace = useWorkspaceStore();

const pxPerBeat = ref(34);
const snapBeats = ref(1);
const tool = ref<"paint" | "slice">("paint");
const showLegacyTracks = ref(false);
const dragOverLaneId = ref<string | null>(null);
const contextMenu = ref<{ itemId: string; x: number; y: number } | null>(null);

const totalBars = computed(() => {
  let maxBeat = 32; // at least 8 bars visible
  for (const lane of daw.playlistLanes) {
    for (const item of lane.items) {
      maxBeat = Math.max(maxBeat, item.start_beat + item.length_beats + 8);
    }
  }
  return Math.max(8, Math.ceil(maxBeat / 4));
});

const totalBeats = computed(() => totalBars.value * 4);
const gridWidth = computed(() => totalBeats.value * pxPerBeat.value);

const selectedItem = computed<{ lane: PlaylistLane; item: PlaylistItem } | null>(() => {
  if (!daw.selectedPlaylistItemId) return null;
  for (const lane of daw.playlistLanes) {
    const item = lane.items.find((it) => it.id === daw.selectedPlaylistItemId);
    if (item) return { lane, item };
  }
  return null;
});

const playheadLeftPx = computed(() => {
  const beat = daw.isPlayingSong ? daw.currentBeat : timeline.playheadBeat;
  return Math.max(0, beat * pxPerBeat.value);
});

const patternById = computed(() => {
  const map = new Map<string, Pattern>();
  for (const pat of daw.patterns) {
    map.set(pat.id, pat);
  }
  return map;
});

interface MiniNoteRect {
  xPct: number;
  yPct: number;
  wPct: number;
}

const miniNotesCache = new Map<string, { sig: string; rects: MiniNoteRect[] }>();

function patternMiniSignature(pat: Pattern, channelCount: number): string {
  let noteCount = 0;
  let stepActive = 0;
  for (const data of Object.values(pat.channel_data)) {
    noteCount += data?.notes?.length ?? 0;
    for (const step of data?.steps ?? []) {
      if (step?.active) stepActive += 1;
    }
  }
  return `${pat.id}:${pat.length_beats}:${pat.step_count}:${channelCount}:${noteCount}:${stepActive}`;
}

function getPatternMiniNotes(item: PlaylistItem): MiniNoteRect[] {
  if (item.kind !== "pattern" || !item.pattern_id) return [];
  const pat = patternById.value.get(item.pattern_id);
  if (!pat) return [];
  const sig = `${item.id}:${item.length_beats}:${item.offset_beats || 0}:${patternMiniSignature(pat, daw.channels.length)}`;
  const cached = miniNotesCache.get(item.id);
  if (cached && cached.sig === sig) return cached.rects;

  const patLen = Math.max(1, pat.length_beats || stepCountToBeats(pat.step_count));
  const rects: MiniNoteRect[] = [];

  let minPitch = 127;
  let maxPitch = 0;
  const rawNotes: Array<{ beat: number; dur: number; pitch: number }> = [];

  for (const ch of daw.channels) {
    const data = pat.channel_data[ch.id];
    if (!data) continue;
    for (const n of data.notes ?? []) {
      rawNotes.push({ beat: n.start, dur: n.duration, pitch: n.pitch });
      if (n.pitch < minPitch) minPitch = n.pitch;
      if (n.pitch > maxPitch) maxPitch = n.pitch;
    }
    const steps = data.steps ?? [];
    for (let i = 0; i < steps.length; i++) {
      if (steps[i]?.active) {
        const pitch = 48 + (ch.order % 8) * 3;
        rawNotes.push({ beat: i * 0.25, dur: 0.22, pitch });
        if (pitch < minPitch) minPitch = pitch;
        if (pitch > maxPitch) maxPitch = pitch;
      }
    }
  }

  if (rawNotes.length === 0) {
    miniNotesCache.set(item.id, { sig, rects });
    return rects;
  }
  const pitchSpan = Math.max(12, maxPitch - minPitch + 2);
  const cycles = Math.max(1, Math.ceil((item.length_beats + (item.offset_beats || 0)) / patLen));

  for (let c = 0; c < cycles && rects.length < 96; c++) {
    for (const n of rawNotes) {
      const localBeat = c * patLen + n.beat - (item.offset_beats || 0);
      if (localBeat < 0 || localBeat >= item.length_beats) continue;
      const xPct = (localBeat / item.length_beats) * 100;
      const wPct = Math.max(
        2,
        (Math.min(n.dur, item.length_beats - localBeat) / item.length_beats) * 100,
      );
      const yPct = 10 + ((maxPitch - n.pitch) / pitchSpan) * 76;
      rects.push({ xPct, yPct, wPct });
      if (rects.length >= 96) break;
    }
  }
  miniNotesCache.set(item.id, { sig, rects });
  return rects;
}

function getAudioPreviewBars(item: PlaylistItem): number[] {
  // Deterministic visual waveform bars keyed on item id/name
  let seed = 17;
  const src = `${item.id}:${item.name}`;
  for (let i = 0; i < src.length; i++) {
    seed = (seed * 31 + src.charCodeAt(i)) % 997;
  }
  const bars: number[] = [];
  for (let i = 0; i < 28; i++) {
    seed = (seed * 1103515245 + 12345) & 0x7fffffff;
    const norm = (seed % 100) / 100;
    bars.push(18 + Math.round(norm * 68));
  }
  return bars;
}

function handleRulerPointerDown(event: PointerEvent): void {
  const el = event.currentTarget as HTMLElement;
  const rect = el.getBoundingClientRect();
  const rawBeat = Math.max(0, (event.clientX - rect.left) / pxPerBeat.value);
  const beat = snapBeats.value > 0 ? snapBeat(rawBeat, snapBeats.value) : rawBeat;
  daw.seekDawBeat(beat);
}

function handleLaneClick(lane: PlaylistLane, event: MouseEvent): void {
  contextMenu.value = null;
  if (tool.value !== "paint") return;
  const target = event.target as HTMLElement;
  if (target.closest(".pl-item")) return;
  const pat = daw.activePattern;
  if (!pat) return;

  const laneEl = event.currentTarget as HTMLElement;
  const rect = laneEl.getBoundingClientRect();
  const rawBeat = Math.max(0, (event.clientX - rect.left) / pxPerBeat.value);
  const startBeat =
    snapBeats.value > 0 ? Math.floor(rawBeat / snapBeats.value) * snapBeats.value : rawBeat;
  daw.placePatternOnLane(lane.id, pat.id, startBeat);
}

function handleStampAtEnd(lane: PlaylistLane): void {
  const pat = daw.activePattern;
  if (!pat) return;
  const maxEnd = lane.items.reduce((acc, it) => Math.max(acc, it.start_beat + it.length_beats), 0);
  daw.placePatternOnLane(lane.id, pat.id, maxEnd);
}

function handleItemPointerDown(lane: PlaylistLane, item: PlaylistItem, event: PointerEvent): void {
  contextMenu.value = null;
  if (event.button === 2) return;
  event.stopPropagation();
  daw.selectedPlaylistItemId = item.id;

  if (tool.value === "slice") {
    const el = event.currentTarget as HTMLElement;
    const rect = el.getBoundingClientRect();
    const relBeat = (event.clientX - rect.left) / pxPerBeat.value;
    const snappedSplit = item.start_beat + snapBeat(relBeat, Math.max(0.25, snapBeats.value));
    daw.slicePlaylistItem(item.id, snappedSplit);
    return;
  }

  const startX = event.clientX;
  const startY = event.clientY;
  const origBeat = item.start_beat;
  const origLaneIdx = daw.playlistLanes.findIndex((l) => l.id === lane.id);

  let moved = false;
  const onMove = (moveEvent: PointerEvent) => {
    const dx = moveEvent.clientX - startX;
    const dy = moveEvent.clientY - startY;
    if (!moved && Math.abs(dx) < 4 && Math.abs(dy) < 4) return;
    moved = true;

    const deltaBeats = dx / pxPerBeat.value;
    const nextBeat =
      snapBeats.value > 0
        ? Math.max(0, snapBeat(origBeat + deltaBeats, snapBeats.value))
        : Math.max(0, origBeat + deltaBeats);

    const laneDelta = Math.round(dy / Math.max(40, lane.height_px));
    const targetLaneIdx = Math.max(
      0,
      Math.min(daw.playlistLanes.length - 1, origLaneIdx + laneDelta),
    );
    const targetLane = daw.playlistLanes[targetLaneIdx];
    if (targetLane) {
      daw.movePlaylistItem(item.id, targetLane.id, nextBeat);
    }
  };
  const onUp = () => {
    window.removeEventListener("pointermove", onMove);
    window.removeEventListener("pointerup", onUp);
  };
  window.addEventListener("pointermove", onMove);
  window.addEventListener("pointerup", onUp);
}

function handleResizePointerDown(item: PlaylistItem, event: PointerEvent): void {
  event.stopPropagation();
  daw.selectedPlaylistItemId = item.id;
  const startX = event.clientX;
  const origLen = item.length_beats;

  const onMove = (moveEvent: PointerEvent) => {
    const deltaBeats = (moveEvent.clientX - startX) / pxPerBeat.value;
    const rawLen = origLen + deltaBeats;
    const nextLen =
      snapBeats.value > 0
        ? Math.max(snapBeats.value, snapBeat(rawLen, snapBeats.value))
        : Math.max(0.25, rawLen);
    daw.resizePlaylistItem(item.id, nextLen);
  };
  const onUp = () => {
    window.removeEventListener("pointermove", onMove);
    window.removeEventListener("pointerup", onUp);
  };
  window.addEventListener("pointermove", onMove);
  window.addEventListener("pointerup", onUp);
}

function openItemInPianoRoll(item: PlaylistItem): void {
  if (item.kind !== "pattern" || !item.pattern_id) return;
  daw.selectPattern(item.pattern_id);
  workspace.focusPanel("pianoRoll");
}

function handleItemContextMenu(item: PlaylistItem, event: MouseEvent): void {
  event.preventDefault();
  event.stopPropagation();
  daw.selectedPlaylistItemId = item.id;
  contextMenu.value = { itemId: item.id, x: event.clientX, y: event.clientY };
}

function handleMakeUnique(itemId: string): void {
  contextMenu.value = null;
  daw.makePlaylistItemUnique(itemId);
}

function handleDuplicateItem(itemId: string): void {
  contextMenu.value = null;
  daw.duplicatePlaylistItem(itemId);
}

function handleSliceMid(item: PlaylistItem): void {
  contextMenu.value = null;
  const mid = item.start_beat + item.length_beats / 2;
  daw.slicePlaylistItem(item.id, mid);
}

function handleDeleteItem(itemId: string): void {
  contextMenu.value = null;
  daw.deletePlaylistItem(itemId);
}

function handleLaneDragOver(laneId: string, event: DragEvent): void {
  event.preventDefault();
  dragOverLaneId.value = laneId;
}

function handleLaneDrop(lane: PlaylistLane, event: DragEvent): void {
  event.preventDefault();
  dragOverLaneId.value = null;
  const dt = event.dataTransfer;
  if (!dt) return;

  const laneEl = event.currentTarget as HTMLElement;
  const rect = laneEl.getBoundingClientRect();
  const rawBeat = Math.max(0, (event.clientX - rect.left) / pxPerBeat.value);
  const startBeat =
    snapBeats.value > 0 ? Math.floor(rawBeat / snapBeats.value) * snapBeats.value : rawBeat;

  const patJson = dt.getData("application/x-musico-pattern");
  if (patJson) {
    try {
      const parsed = JSON.parse(patJson) as { id: string };
      if (parsed.id) {
        daw.placePatternOnLane(lane.id, parsed.id, startBeat);
      }
    } catch {
      // Ignore malformed drop
    }
    return;
  }

  const sampleJson = dt.getData("application/x-musico-sample");
  if (sampleJson) {
    try {
      const sample = JSON.parse(sampleJson) as StarterSample;
      daw.placeAudioOnLane(lane.id, {
        name: sample.name,
        storagePath: sample.url,
        startBeat,
        lengthBeats: 2,
        color: "#38bdf8",
      });
    } catch {
      // Ignore malformed drop
    }
    return;
  }

  const assetJson = dt.getData("application/x-musico-asset");
  if (assetJson) {
    try {
      const asset = JSON.parse(assetJson) as AssetRecord;
      const name = asset.storage_path.split("/").pop() || "Audio Clip";
      daw.placeAudioOnLane(lane.id, {
        name,
        storagePath: asset.download_url || asset.storage_path,
        assetId: asset.id,
        startBeat,
        lengthBeats: 4,
        color: "#a78bfa",
      });
    } catch {
      // Ignore malformed drop
    }
  }
}
</script>

<template>
  <div class="playlist-shell" data-testid="playlist-view" @click="contextMenu = null">
    <!-- Top Playlist Toolbar -->
    <div class="pl-toolbar">
      <div class="pl-group">
        <label class="pl-field">
          <span>Stamp</span>
          <select
            :value="daw.activePattern?.id ?? ''"
            aria-label="Active pattern to stamp on Playlist"
            @change="daw.selectPattern(($event.target as HTMLSelectElement).value)"
          >
            <option v-for="pat in daw.patterns" :key="pat.id" :value="pat.id">
              {{ pat.name }}
            </option>
          </select>
        </label>

        <div class="tool-seg" role="group" aria-label="Playlist tools">
          <button
            type="button"
            class="seg-btn"
            :class="{ active: tool === 'paint' }"
            title="Click lane to paint pattern; drag items to move"
            @click="tool = 'paint'"
          >
            Paint
          </button>
          <button
            type="button"
            class="seg-btn"
            :class="{ active: tool === 'slice' }"
            title="Click an item to slice it at the beat"
            @click="tool = 'slice'"
          >
            Slice
          </button>
        </div>

        <label class="pl-field">
          <span>Snap</span>
          <select v-model.number="snapBeats" aria-label="Playlist snap">
            <option :value="4">1 Bar</option>
            <option :value="1">1 Beat</option>
            <option :value="0.5">1/2 Beat</option>
            <option :value="0.25">1/4 Beat</option>
            <option :value="0">None</option>
          </select>
        </label>

        <button
          type="button"
          class="mini-btn"
          title="Add a new arrangement lane"
          @click="daw.addPlaylistLane()"
        >
          + Lane
        </button>

        <button
          type="button"
          class="toggle-chip"
          :class="{ active: daw.loopEnabled }"
          title="Toggle SONG loop region"
          @click="daw.setLoopRange(!daw.loopEnabled)"
        >
          Loop {{ Math.round(daw.loopStartBeat / 4) + 1 }}–{{ Math.round(daw.loopEndBeat / 4) }}
        </button>
      </div>

      <!-- Selected Item Actions -->
      <div v-if="selectedItem" class="pl-group selected-actions">
        <span class="sel-label">{{ selectedItem.item.name }}</span>
        <button
          v-if="selectedItem.item.kind === 'pattern'"
          type="button"
          class="mini-btn accent"
          data-testid="make-unique-btn"
          title="Fork pattern into an independent copy for this instance only"
          @click="handleMakeUnique(selectedItem.item.id)"
        >
          Make Unique
        </button>
        <button
          v-if="selectedItem.item.kind === 'pattern'"
          type="button"
          class="mini-btn"
          @click="openItemInPianoRoll(selectedItem.item)"
        >
          Edit Pattern
        </button>
        <button type="button" class="mini-btn" @click="handleDuplicateItem(selectedItem.item.id)">
          Dup
        </button>
        <button type="button" class="mini-btn" @click="handleSliceMid(selectedItem.item)">
          Slice
        </button>
        <button
          type="button"
          class="mini-btn danger"
          @click="handleDeleteItem(selectedItem.item.id)"
        >
          Del
        </button>
      </div>

      <div class="pl-group">
        <button
          type="button"
          class="mini-btn"
          title="Zoom out"
          @click="pxPerBeat = Math.max(18, pxPerBeat - 6)"
        >
          −
        </button>
        <button
          type="button"
          class="mini-btn"
          title="Zoom in"
          @click="pxPerBeat = Math.min(80, pxPerBeat + 6)"
        >
          +
        </button>
        <button
          type="button"
          class="toggle-chip"
          :class="{ active: showLegacyTracks }"
          title="Toggle legacy Phase 2–4 linear tracks view"
          @click="showLegacyTracks = !showLegacyTracks"
        >
          {{ showLegacyTracks ? "DAW Playlist" : "Legacy Tracks" }}
        </button>
      </div>
    </div>

    <!-- Optional Legacy Linear Tracks Fallback -->
    <div v-if="showLegacyTracks" class="legacy-host">
      <StudioTimeline docked />
    </div>

    <!-- Primary FL-Style Pattern Playlist -->
    <div v-else class="pl-viewport">
      <!-- Ruler Row -->
      <div class="pl-ruler-row">
        <div class="lane-header-corner">
          <span>TRACKS ({{ daw.playlistLanes.length }})</span>
        </div>
        <div
          class="pl-ruler-track"
          :style="{ width: `${gridWidth}px` }"
          @pointerdown="handleRulerPointerDown"
        >
          <!-- Loop Region Overlay -->
          <div
            v-if="daw.loopEnabled"
            class="loop-region-bar"
            :style="{
              left: `${daw.loopStartBeat * pxPerBeat}px`,
              width: `${Math.max(4, (daw.loopEndBeat - daw.loopStartBeat) * pxPerBeat)}px`,
            }"
          />
          <div
            v-for="bar in totalBars"
            :key="bar"
            class="pl-bar-cell"
            :style="{ left: `${(bar - 1) * 4 * pxPerBeat}px`, width: `${4 * pxPerBeat}px` }"
          >
            {{ bar }}
          </div>
          <div class="playhead-cap" :style="{ left: `${playheadLeftPx}px` }" />
        </div>
      </div>

      <!-- Lanes -->
      <div class="pl-lanes-wrap">
        <div
          v-for="lane in daw.playlistLanes"
          :key="lane.id"
          class="pl-lane-row"
          :class="{ muted: lane.muted, dropTarget: dragOverLaneId === lane.id }"
          :style="{ height: `${lane.height_px}px` }"
        >
          <!-- Sticky Left Lane Header -->
          <div class="pl-lane-header">
            <span class="lane-color-bar" :style="{ background: lane.color }" />
            <input
              :value="lane.name"
              type="text"
              class="lane-name-input"
              aria-label="Lane name"
              @change="
                daw.updatePlaylistLane(lane.id, {
                  name: ($event.target as HTMLInputElement).value,
                })
              "
            />
            <div class="lane-btns">
              <button
                type="button"
                class="led-mini"
                :class="{ onMute: lane.muted }"
                title="Mute lane"
                @click="daw.updatePlaylistLane(lane.id, { muted: !lane.muted })"
              >
                M
              </button>
              <button
                type="button"
                class="led-mini"
                :class="{ onSolo: lane.solo }"
                title="Solo lane"
                @click="daw.updatePlaylistLane(lane.id, { solo: !lane.solo })"
              >
                S
              </button>
              <button
                type="button"
                class="led-mini add"
                :title="`Place ${daw.activePattern?.name ?? 'Pattern'} on ${lane.name}`"
                @click="handleStampAtEnd(lane)"
              >
                +
              </button>
              <button
                v-if="daw.playlistLanes.length > 1"
                type="button"
                class="led-mini del"
                title="Delete lane"
                @click="daw.deletePlaylistLane(lane.id)"
              >
                ×
              </button>
            </div>
          </div>

          <!-- Lane Grid Canvas Area -->
          <div
            class="pl-lane-grid"
            data-testid="playlist-lane-grid"
            :style="{
              width: `${gridWidth}px`,
              backgroundSize: `${4 * pxPerBeat}px 100%, ${pxPerBeat}px 100%`,
            }"
            @click="handleLaneClick(lane, $event)"
            @dragover="handleLaneDragOver(lane.id, $event)"
            @dragleave="dragOverLaneId = null"
            @drop="handleLaneDrop(lane, $event)"
          >
            <!-- Playhead Line -->
            <div class="playhead-line" :style="{ left: `${playheadLeftPx}px` }" />

            <!-- Items -->
            <div
              v-for="item in lane.items"
              :key="item.id"
              class="pl-item"
              data-testid="playlist-item"
              :data-kind="item.kind"
              :data-pattern-id="item.pattern_id ?? ''"
              :class="{ selected: daw.selectedPlaylistItemId === item.id }"
              :style="{
                left: `${item.start_beat * pxPerBeat}px`,
                width: `${Math.max(24, item.length_beats * pxPerBeat)}px`,
                '--item-color': item.color || lane.color,
              }"
              @pointerdown="handleItemPointerDown(lane, item, $event)"
              @dblclick.stop="openItemInPianoRoll(item)"
              @contextmenu="handleItemContextMenu(item, $event)"
            >
              <div class="item-head">
                <span class="item-kind-tag">
                  {{
                    item.kind === "pattern" ? "PAT" : item.kind === "automation" ? "AUTO" : "AUD"
                  }}
                </span>
                <span class="item-title">{{ item.name }}</span>
              </div>

              <!-- Pattern Mini Note Preview -->
              <div v-if="item.kind === 'pattern'" class="item-preview">
                <span
                  v-for="(r, idx) in getPatternMiniNotes(item)"
                  :key="idx"
                  class="mini-note"
                  :style="{
                    left: `${r.xPct}%`,
                    top: `${r.yPct}%`,
                    width: `${r.wPct}%`,
                  }"
                />
              </div>

              <!-- Automation Breakpoint Curve Editor -->
              <AutomationClipOverlay
                v-else-if="
                  item.kind === 'automation' && daw.getAutomationClip(item.automation_clip_id)
                "
                :clip="daw.getAutomationClip(item.automation_clip_id)!"
                :length-beats="item.length_beats"
                :width-px="Math.max(24, item.length_beats * pxPerBeat)"
                :height-px="lane.height_px"
              />

              <!-- Audio Waveform Preview -->
              <div v-else-if="item.kind === 'audio'" class="item-waveform">
                <span
                  v-for="(hPct, idx) in getAudioPreviewBars(item)"
                  :key="idx"
                  class="wave-bar"
                  :style="{ height: `${hPct}%` }"
                />
              </div>

              <!-- Right Edge Resize Handle -->
              <div
                class="resize-edge"
                title="Drag to resize item length"
                @pointerdown="handleResizePointerDown(item, $event)"
              />
            </div>
          </div>
        </div>
      </div>
    </div>

    <!-- Floating Context Menu -->
    <div
      v-if="contextMenu"
      class="pl-context-menu"
      :style="{ left: `${contextMenu.x}px`, top: `${contextMenu.y}px` }"
      @click.stop
    >
      <button type="button" @click="handleMakeUnique(contextMenu.itemId)">Make Unique</button>
      <button type="button" @click="handleDuplicateItem(contextMenu.itemId)">Duplicate</button>
      <button type="button" class="danger" @click="handleDeleteItem(contextMenu.itemId)">
        Delete
      </button>
    </div>
  </div>
</template>

<style scoped>
.playlist-shell {
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 220px;
  gap: 0.45rem;
}

.pl-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 0.4rem 0.65rem;
  padding: 0.35rem 0.5rem;
  border: 1px solid var(--daw-border);
  border-radius: 6px;
  background: var(--daw-bg-surface);
}

.pl-group {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 0.3rem;
}

.selected-actions {
  padding-left: 0.45rem;
  border-left: 1px solid var(--daw-border);
}

.sel-label {
  font-size: 0.72rem;
  font-weight: 700;
  color: var(--daw-text);
  max-width: 140px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.pl-field {
  display: inline-flex;
  align-items: center;
  gap: 0.25rem;
  font-size: 0.7rem;
  color: var(--daw-text-muted);
}

.pl-field select {
  height: 24px;
  padding: 0 0.35rem;
  border: 1px solid var(--daw-border);
  border-radius: 4px;
  background: var(--daw-bg-deep);
  color: var(--daw-text);
  font-size: 0.72rem;
}

.tool-seg {
  display: inline-flex;
  gap: 2px;
}

.seg-btn,
.mini-btn,
.toggle-chip {
  height: 24px;
  padding: 0 0.45rem;
  border-radius: 4px;
  border: 1px solid var(--daw-border);
  background: var(--daw-bg-deep);
  color: var(--daw-text-muted);
  font-size: 0.7rem;
  font-weight: 600;
  cursor: pointer;
}

.seg-btn.active,
.toggle-chip.active,
.mini-btn.accent {
  border-color: var(--daw-teal);
  background: rgba(45, 212, 191, 0.16);
  color: var(--daw-teal);
}

.mini-btn.danger {
  border-color: var(--daw-coral);
  color: var(--daw-coral);
}

.legacy-host {
  flex: 1;
  overflow: auto;
}

.pl-viewport {
  flex: 1 1 auto;
  overflow: auto;
  border: 1px solid var(--daw-border);
  border-radius: 6px;
  background: #0b0e16;
  min-height: 190px;
}

.pl-ruler-row {
  position: sticky;
  top: 0;
  z-index: 6;
  display: flex;
  height: 24px;
  background: #121723;
  border-bottom: 1px solid var(--daw-border-strong);
}

.lane-header-corner {
  position: sticky;
  left: 0;
  z-index: 7;
  width: 168px;
  flex-shrink: 0;
  display: flex;
  align-items: center;
  padding: 0 0.5rem;
  font-family: var(--daw-mono);
  font-size: 0.64rem;
  font-weight: 700;
  color: var(--daw-text-dim);
  background: #121723;
  border-right: 1px solid var(--daw-border-strong);
  box-sizing: border-box;
}

.pl-ruler-track {
  position: relative;
  height: 24px;
  flex-shrink: 0;
  cursor: pointer;
}

.loop-region-bar {
  position: absolute;
  top: 0;
  bottom: 0;
  background: rgba(245, 158, 11, 0.22);
  border-left: 2px solid var(--daw-amber);
  border-right: 2px solid var(--daw-amber);
  pointer-events: none;
}

.pl-bar-cell {
  position: absolute;
  top: 0;
  bottom: 0;
  padding-left: 4px;
  display: flex;
  align-items: center;
  font-family: var(--daw-mono);
  font-size: 0.66rem;
  color: var(--daw-text-muted);
  border-left: 1px solid #2b354b;
  box-sizing: border-box;
  user-select: none;
}

.playhead-cap {
  position: absolute;
  top: 0;
  width: 8px;
  height: 24px;
  margin-left: -4px;
  background: rgba(249, 115, 22, 0.35);
  border-left: 2px solid #f97316;
  pointer-events: none;
}

.pl-lanes-wrap {
  display: flex;
  flex-direction: column;
}

.pl-lane-row {
  display: flex;
  border-bottom: 1px solid #181f2e;
}

.pl-lane-row.muted {
  opacity: 0.55;
}

.pl-lane-row.dropTarget .pl-lane-grid {
  background-color: rgba(45, 212, 191, 0.08);
}

.pl-lane-header {
  position: sticky;
  left: 0;
  z-index: 4;
  width: 168px;
  flex-shrink: 0;
  display: flex;
  align-items: center;
  gap: 0.3rem;
  padding: 0 0.35rem 0 0;
  background: #131824;
  border-right: 1px solid var(--daw-border-strong);
  box-sizing: border-box;
}

.lane-color-bar {
  width: 4px;
  align-self: stretch;
  flex-shrink: 0;
}

.lane-name-input {
  flex: 1;
  min-width: 0;
  background: transparent;
  border: 1px solid transparent;
  border-radius: 3px;
  color: var(--daw-text);
  font-size: 0.72rem;
  font-weight: 600;
  padding: 0.12rem 0.2rem;
}

.lane-name-input:focus {
  outline: none;
  border-color: var(--daw-teal);
  background: #0d111a;
}

.lane-btns {
  display: inline-flex;
  gap: 2px;
  flex-shrink: 0;
}

.led-mini {
  width: 18px;
  height: 18px;
  padding: 0;
  border-radius: 3px;
  border: 1px solid var(--daw-border);
  background: #0d111a;
  color: var(--daw-text-muted);
  font-size: 0.62rem;
  font-weight: 700;
  cursor: pointer;
}

.led-mini.onMute {
  background: rgba(251, 113, 133, 0.24);
  border-color: var(--daw-coral);
  color: var(--daw-coral);
}

.led-mini.onSolo {
  background: rgba(250, 204, 21, 0.24);
  border-color: #facc15;
  color: #fde047;
}

.led-mini.add {
  color: var(--daw-teal);
}

.led-mini.del:hover {
  color: var(--daw-coral);
  border-color: var(--daw-coral);
}

.pl-lane-grid {
  position: relative;
  flex-shrink: 0;
  height: 100%;
  background-image:
    linear-gradient(to right, #283247 1px, transparent 1px),
    linear-gradient(to right, #151c2a 1px, transparent 1px);
  cursor: crosshair;
}

.playhead-line {
  position: absolute;
  top: 0;
  bottom: 0;
  width: 1.5px;
  background: #f97316;
  pointer-events: none;
  z-index: 3;
}

.pl-item {
  position: absolute;
  top: 3px;
  bottom: 3px;
  border-radius: 5px;
  border: 1px solid color-mix(in srgb, var(--item-color) 75%, #ffffff 10%);
  background: color-mix(in srgb, var(--item-color) 20%, #0f1420 80%);
  overflow: hidden;
  display: flex;
  flex-direction: column;
  cursor: grab;
  user-select: none;
  z-index: 2;
}

.pl-item.selected {
  box-shadow: 0 0 0 1.5px #f8fafc;
  z-index: 3;
}

.item-head {
  display: flex;
  align-items: center;
  gap: 0.25rem;
  padding: 1px 6px 1px 4px;
  background: color-mix(in srgb, var(--item-color) 42%, #0e131e 58%);
  font-size: 0.66rem;
  font-weight: 700;
  color: #f8fafc;
  line-height: 1.3;
  flex-shrink: 0;
}

.item-kind-tag {
  font-family: var(--daw-mono);
  font-size: 0.56rem;
  padding: 0 3px;
  border-radius: 2px;
  background: rgba(0, 0, 0, 0.35);
}

.item-title {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.item-preview {
  position: relative;
  flex: 1;
  min-height: 12px;
}

.mini-note {
  position: absolute;
  height: 3px;
  border-radius: 1px;
  background: color-mix(in srgb, var(--item-color) 90%, #ffffff 10%);
}

.item-waveform {
  flex: 1;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 1px;
  padding: 2px 4px;
}

.wave-bar {
  flex: 1;
  background: color-mix(in srgb, var(--item-color) 75%, #ffffff 25%);
  border-radius: 1px;
}

.resize-edge {
  position: absolute;
  top: 0;
  right: 0;
  bottom: 0;
  width: 7px;
  cursor: ew-resize;
  background: linear-gradient(to right, transparent, rgba(255, 255, 255, 0.18));
}

.pl-context-menu {
  position: fixed;
  z-index: 50;
  display: flex;
  flex-direction: column;
  min-width: 130px;
  padding: 4px;
  border-radius: 6px;
  border: 1px solid var(--daw-border-strong);
  background: #141925;
  box-shadow: 0 10px 24px rgba(0, 0, 0, 0.5);
}

.pl-context-menu button {
  text-align: left;
  padding: 0.32rem 0.55rem;
  border: none;
  border-radius: 4px;
  background: transparent;
  color: var(--daw-text);
  font-size: 0.74rem;
  cursor: pointer;
}

.pl-context-menu button:hover {
  background: var(--daw-bg-hover);
}

.pl-context-menu button.danger {
  color: var(--daw-coral);
}
</style>

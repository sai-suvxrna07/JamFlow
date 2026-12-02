<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from "vue";

import { attachDawShortcuts } from "../lib/shortcuts";
import { useTimelineStore } from "../stores/timeline";
import {
  PANEL_META,
  type DockZone,
  type WorkspacePanelId,
  useWorkspaceStore,
} from "../stores/workspace";
import AiAssistantPanel from "./AiAssistantPanel.vue";
import AudioWaveform from "./AudioWaveform.vue";
import PianoRoll from "./PianoRoll.vue";
import StemsPanel from "./StemsPanel.vue";
import StudioTimeline from "./StudioTimeline.vue";
import TopTransportBar from "./TopTransportBar.vue";

const emit = defineEmits<{
  (e: "back"): void;
}>();

const store = useTimelineStore();
const workspace = useWorkspaceStore();

const workspaceBodyRef = ref<HTMLElement | null>(null);
const topRowRef = ref<HTMLElement | null>(null);
const draggedPanel = ref<WorkspacePanelId | null>(null);

const mainTopTabs = computed(() => workspace.visiblePanelsInZone("mainTop"));
const rightTopTabs = computed(() => workspace.visiblePanelsInZone("rightTop"));
const bottomTabs = computed(() => workspace.visiblePanelsInZone("bottom"));

const activeMainTop = computed(() => workspace.resolveActiveTab("mainTop"));
const activeRightTop = computed(() => workspace.resolveActiveTab("rightTop"));
const activeBottom = computed(() => workspace.resolveActiveTab("bottom"));

const hasTopRow = computed(() => mainTopTabs.value.length > 0 || rightTopTabs.value.length > 0);
const hasBottomRow = computed(() => bottomTabs.value.length > 0);

function handleAudioFileChange(clipId: string, event: Event): void {
  const input = event.target as HTMLInputElement;
  const file = input.files?.[0];
  if (file) {
    store.attachLocalAudioFile(clipId, file);
  }
}

function startDrawerResize(startEvent: PointerEvent): void {
  const startX = startEvent.clientX;
  const startWidth = workspace.leftDrawerWidth;
  const onMove = (moveEvent: PointerEvent) => {
    workspace.setLeftDrawerWidth(startWidth + (moveEvent.clientX - startX));
    store.dirty = true;
  };
  const onUp = () => {
    window.removeEventListener("pointermove", onMove);
    window.removeEventListener("pointerup", onUp);
  };
  window.addEventListener("pointermove", onMove);
  window.addEventListener("pointerup", onUp);
}

function startVerticalResize(startEvent: PointerEvent): void {
  const container = workspaceBodyRef.value;
  if (!container) return;
  const rect = container.getBoundingClientRect();
  if (rect.height <= 0) return;

  const updateFromClientY = (clientY: number) => {
    const pct = ((clientY - rect.top) / rect.height) * 100;
    workspace.setSplitRatio(pct);
    store.dirty = true;
  };
  updateFromClientY(startEvent.clientY);

  const onMove = (moveEvent: PointerEvent) => updateFromClientY(moveEvent.clientY);
  const onUp = () => {
    window.removeEventListener("pointermove", onMove);
    window.removeEventListener("pointerup", onUp);
  };
  window.addEventListener("pointermove", onMove);
  window.addEventListener("pointerup", onUp);
}

function startHorizontalResize(startEvent: PointerEvent): void {
  const container = topRowRef.value;
  if (!container) return;
  const rect = container.getBoundingClientRect();
  if (rect.width <= 0) return;

  const updateFromClientX = (clientX: number) => {
    const pct = ((clientX - rect.left) / rect.width) * 100;
    workspace.setRightSplitRatio(pct);
    store.dirty = true;
  };
  updateFromClientX(startEvent.clientX);

  const onMove = (moveEvent: PointerEvent) => updateFromClientX(moveEvent.clientX);
  const onUp = () => {
    window.removeEventListener("pointermove", onMove);
    window.removeEventListener("pointerup", onUp);
  };
  window.addEventListener("pointermove", onMove);
  window.addEventListener("pointerup", onUp);
}

function onTabDragStart(panelId: WorkspacePanelId): void {
  draggedPanel.value = panelId;
}

function onZoneDrop(targetZone: DockZone): void {
  if (draggedPanel.value) {
    workspace.movePanel(draggedPanel.value, targetZone);
    store.dirty = true;
  }
  draggedPanel.value = null;
}

function cycleMovePanel(panelId: WorkspacePanelId, currentZone: DockZone): void {
  const nextZone: DockZone =
    currentZone === "mainTop" ? "rightTop" : currentZone === "rightTop" ? "bottom" : "mainTop";
  workspace.movePanel(panelId, nextZone);
  store.dirty = true;
}

let detachShortcuts: (() => void) | null = null;

onMounted(() => {
  detachShortcuts = attachDawShortcuts({
    onTogglePlay: () => {
      void store.togglePlayback();
    },
    onTogglePlaybackMode: () => {
      store.togglePlaybackMode();
    },
    onToggleMetronome: () => {
      store.toggleMetronome();
    },
    onSave: () => {
      void store.saveTimeline();
    },
    onUndo: () => {
      store.undo();
    },
    onRedo: () => {
      store.redo();
    },
    onTogglePanel: (panel) => {
      workspace.togglePanel(panel);
      store.dirty = true;
    },
  });
});

onUnmounted(() => {
  detachShortcuts?.();
  detachShortcuts = null;
});
</script>

<template>
  <div v-if="store.project" class="daw-shell">
    <TopTransportBar @back="emit('back')" />

    <p v-if="store.error" class="feedback error studio-error" role="alert">{{ store.error }}</p>

    <div class="daw-main">
      <!-- Collapsible Left Browser Drawer -->
      <aside
        v-if="workspace.leftDrawerOpen"
        class="browser-drawer"
        :style="{ width: `${workspace.leftDrawerWidth}px` }"
        aria-label="Browser drawer"
      >
        <div class="dock-header">
          <span class="dock-title" style="--dot-color: var(--daw-sky)">Browser</span>
          <button
            type="button"
            class="icon-btn"
            title="Hide Browser (F8)"
            @click="workspace.togglePanel('browser')"
          >
            ×
          </button>
        </div>
        <div class="drawer-body">
          <div class="browser-section">
            <div class="browser-heading">Project Tracks ({{ store.tracks.length }})</div>
            <p v-if="store.tracks.length === 0" class="muted small-text">No tracks yet.</p>
            <ul v-else class="browser-list">
              <li v-for="track in store.tracks" :key="track.id" class="browser-item">
                <span class="kind-badge" :data-kind="track.kind">{{ track.kind }}</span>
                <span class="truncate">{{ track.name }}</span>
              </li>
            </ul>
          </div>
          <div class="browser-section">
            <div class="browser-heading">Quick Actions</div>
            <div class="drawer-actions">
              <button type="button" class="btn secondary small-btn" @click="store.addTrack('midi')">
                + MIDI Track
              </button>
              <button
                type="button"
                class="btn secondary small-btn"
                @click="store.addTrack('audio')"
              >
                + Audio Track
              </button>
            </div>
          </div>
          <div class="browser-section">
            <div class="browser-heading">Shortcuts</div>
            <dl class="shortcut-list">
              <div>
                <dt>Space</dt>
                <dd>Play / Stop</dd>
              </div>
              <div>
                <dt>L / M</dt>
                <dd>PAT-SONG / Click</dd>
              </div>
              <div>
                <dt>Ctrl+Z</dt>
                <dd>Undo / Redo</dd>
              </div>
              <div>
                <dt>Ctrl+S</dt>
                <dd>Save project</dd>
              </div>
              <div>
                <dt>F5–F10</dt>
                <dd>Toggle panels</dd>
              </div>
            </dl>
          </div>
        </div>
      </aside>

      <div
        v-if="workspace.leftDrawerOpen"
        class="resize-handle vertical"
        role="separator"
        aria-orientation="vertical"
        aria-label="Resize browser drawer"
        @pointerdown.prevent="startDrawerResize"
      />

      <!-- Main Dockable Workspace Grid -->
      <div ref="workspaceBodyRef" class="dock-workspace">
        <!-- Maximized Panel View -->
        <section
          v-if="workspace.maximizedPanel"
          class="dock-pane maximized"
          :data-panel="workspace.maximizedPanel"
        >
          <div class="dock-header">
            <span
              class="dock-title"
              :style="{ '--dot-color': PANEL_META[workspace.maximizedPanel].accent }"
            >
              {{ PANEL_META[workspace.maximizedPanel].label }}
            </span>
            <div class="dock-controls">
              <button
                type="button"
                class="icon-btn"
                title="Restore panel layout"
                @click="workspace.toggleMaximize(workspace.maximizedPanel)"
              >
                Restore
              </button>
            </div>
          </div>
          <div class="dock-content">
            <StudioTimeline v-if="workspace.maximizedPanel === 'playlist'" docked />
            <div v-else-if="workspace.maximizedPanel === 'aiStudio'" class="ai-stack">
              <AiAssistantPanel />
              <StemsPanel />
            </div>
            <div v-else-if="workspace.maximizedPanel === 'pianoRoll'" class="piano-dock">
              <template v-if="store.selectedClipContext">
                <div class="clip-inspector">
                  <label class="inspector-field wide">
                    <span>Clip name</span>
                    <input
                      :value="store.selectedClipContext.clip.name"
                      type="text"
                      maxlength="120"
                      @input="
                        store.updateClipMeta(store.selectedClipContext.clip.id, {
                          name: ($event.target as HTMLInputElement).value,
                        })
                      "
                    />
                  </label>
                  <label class="inspector-field">
                    <span>Start beat</span>
                    <input
                      :value="store.selectedClipContext.clip.start_beat"
                      type="number"
                      min="0"
                      step="1"
                      @input="
                        store.updateClipMeta(store.selectedClipContext.clip.id, {
                          start_beat: Math.max(
                            0,
                            Number(($event.target as HTMLInputElement).value),
                          ),
                        })
                      "
                    />
                  </label>
                  <label class="inspector-field">
                    <span>Length</span>
                    <input
                      :value="store.selectedClipContext.clip.length_beats"
                      type="number"
                      min="1"
                      max="256"
                      step="1"
                      @input="
                        store.updateClipMeta(store.selectedClipContext.clip.id, {
                          length_beats: Math.max(
                            1,
                            Number(($event.target as HTMLInputElement).value),
                          ),
                        })
                      "
                    />
                  </label>
                  <button
                    type="button"
                    class="btn danger small-btn"
                    @click="
                      store.deleteClip(
                        store.selectedClipContext.track.id,
                        store.selectedClipContext.clip.id,
                      )
                    "
                  >
                    Delete clip
                  </button>
                </div>
                <PianoRoll
                  v-if="store.selectedClipContext.track.kind === 'midi'"
                  :clip="store.selectedClipContext.clip"
                  @toggle-note="
                    store.toggleMidiNote(
                      store.selectedClipContext.clip.id,
                      $event.pitch,
                      $event.start,
                      $event.duration,
                      $event.velocity,
                    )
                  "
                />
                <div v-else class="audio-editor">
                  <div class="audio-inputs">
                    <label class="inspector-field wide">
                      <span>Audio URL / storage path</span>
                      <input
                        :value="store.selectedClipContext.clip.storage_path ?? ''"
                        type="text"
                        placeholder="https://... or upload local file"
                        @input="
                          store.updateClipMeta(store.selectedClipContext.clip.id, {
                            storage_path: ($event.target as HTMLInputElement).value || null,
                          })
                        "
                      />
                    </label>
                    <label class="inspector-field">
                      <span>Load local file</span>
                      <input
                        type="file"
                        accept="audio/*"
                        @change="handleAudioFileChange(store.selectedClipContext.clip.id, $event)"
                      />
                    </label>
                  </div>
                  <AudioWaveform
                    :audio-url="
                      store.localAudioUrls[store.selectedClipContext.clip.id] ??
                      store.selectedClipContext.clip.storage_path
                    "
                  />
                </div>
              </template>
              <p v-else class="muted">Select a clip in the Playlist to inspect or edit notes.</p>
            </div>
            <div v-else-if="workspace.maximizedPanel === 'channelRack'" class="placeholder-dock">
              <h3>Channel Rack &amp; Step Sequencer</h3>
              <p class="muted">
                Tracks in project: {{ store.tracks.length }}. Full 16/32/64-step sequencer, built-in
                kits, and sample drag-and-drop arrive in DAW Phase 2.
              </p>
            </div>
            <div v-else-if="workspace.maximizedPanel === 'mixer'" class="placeholder-dock">
              <h3>Mixer Console</h3>
              <p class="muted">
                Quick track levels are active in Playlist. 16-insert Mixer, FX rack, Sends,
                AudioWorklet metering, and WAV bounce arrive in DAW Phase 4.
              </p>
            </div>
          </div>
        </section>

        <!-- Standard Multi-Pane Dock Layout -->
        <template v-else>
          <div
            v-if="hasTopRow"
            ref="topRowRef"
            class="dock-top-row"
            :style="{ flex: hasBottomRow ? `0 0 ${workspace.splitRatio}%` : '1 1 auto' }"
          >
            <!-- Main Top Dock Group -->
            <section
              v-if="mainTopTabs.length > 0 && activeMainTop"
              class="dock-pane"
              :style="{
                flex: rightTopTabs.length > 0 ? `0 0 ${workspace.rightSplitRatio}%` : '1 1 auto',
              }"
              data-zone="mainTop"
              @dragover.prevent
              @drop="onZoneDrop('mainTop')"
            >
              <div class="dock-header">
                <div class="tab-strip" role="tablist" aria-label="Main workspace tabs">
                  <button
                    v-for="tabId in mainTopTabs"
                    :key="tabId"
                    type="button"
                    role="tab"
                    draggable="true"
                    class="dock-tab"
                    :class="{ active: activeMainTop === tabId }"
                    :aria-selected="activeMainTop === tabId"
                    :style="{ '--tab-accent': PANEL_META[tabId].accent }"
                    @dragstart="onTabDragStart(tabId)"
                    @click="workspace.setActiveTab('mainTop', tabId)"
                  >
                    {{ PANEL_META[tabId].label }}
                  </button>
                </div>
                <div class="dock-controls">
                  <button
                    type="button"
                    class="icon-btn"
                    title="Move active tab to another dock zone"
                    @click="cycleMovePanel(activeMainTop, 'mainTop')"
                  >
                    ⇄
                  </button>
                  <button
                    type="button"
                    class="icon-btn"
                    title="Maximize panel"
                    @click="workspace.toggleMaximize(activeMainTop)"
                  >
                    ⤢
                  </button>
                  <button
                    type="button"
                    class="icon-btn"
                    title="Hide panel"
                    @click="workspace.togglePanel(activeMainTop)"
                  >
                    ×
                  </button>
                </div>
              </div>
              <div class="dock-content">
                <StudioTimeline v-if="activeMainTop === 'playlist'" docked />
                <div v-else-if="activeMainTop === 'aiStudio'" class="ai-stack">
                  <AiAssistantPanel />
                  <StemsPanel />
                </div>
                <div v-else-if="activeMainTop === 'pianoRoll'" class="piano-dock">
                  <PianoRoll
                    v-if="
                      store.selectedClipContext && store.selectedClipContext.track.kind === 'midi'
                    "
                    :clip="store.selectedClipContext.clip"
                    @toggle-note="
                      store.toggleMidiNote(
                        store.selectedClipContext.clip.id,
                        $event.pitch,
                        $event.start,
                        $event.duration,
                        $event.velocity,
                      )
                    "
                  />
                  <p v-else class="muted">Select a MIDI clip in the Playlist to edit notes.</p>
                </div>
                <div v-else-if="activeMainTop === 'channelRack'" class="placeholder-dock">
                  <h3>Channel Rack &amp; Step Sequencer</h3>
                  <p class="muted">
                    {{ store.tracks.length }} track(s) loaded. Full 16/32/64-step LED sequencer and
                    built-in kits land in DAW Phase 2.
                  </p>
                </div>
                <div v-else-if="activeMainTop === 'mixer'" class="placeholder-dock">
                  <h3>Mixer Console</h3>
                  <p class="muted">
                    16 stereo inserts, reorderable FX rack, Sends, and AudioWorklet peak/RMS meters
                    land in DAW Phase 4.
                  </p>
                </div>
              </div>
            </section>

            <div
              v-if="mainTopTabs.length > 0 && rightTopTabs.length > 0"
              class="resize-handle vertical"
              role="separator"
              aria-orientation="vertical"
              aria-label="Resize side panel"
              @pointerdown.prevent="startHorizontalResize"
            />

            <!-- Right Top Dock Group -->
            <section
              v-if="rightTopTabs.length > 0 && activeRightTop"
              class="dock-pane"
              style="flex: 1 1 0%"
              data-zone="rightTop"
              @dragover.prevent
              @drop="onZoneDrop('rightTop')"
            >
              <div class="dock-header">
                <div class="tab-strip" role="tablist" aria-label="Right dock tabs">
                  <button
                    v-for="tabId in rightTopTabs"
                    :key="tabId"
                    type="button"
                    role="tab"
                    draggable="true"
                    class="dock-tab"
                    :class="{ active: activeRightTop === tabId }"
                    :aria-selected="activeRightTop === tabId"
                    :style="{ '--tab-accent': PANEL_META[tabId].accent }"
                    @dragstart="onTabDragStart(tabId)"
                    @click="workspace.setActiveTab('rightTop', tabId)"
                  >
                    {{ PANEL_META[tabId].label }}
                  </button>
                </div>
                <div class="dock-controls">
                  <button
                    type="button"
                    class="icon-btn"
                    title="Move active tab to another dock zone"
                    @click="cycleMovePanel(activeRightTop, 'rightTop')"
                  >
                    ⇄
                  </button>
                  <button
                    type="button"
                    class="icon-btn"
                    title="Maximize panel"
                    @click="workspace.toggleMaximize(activeRightTop)"
                  >
                    ⤢
                  </button>
                  <button
                    type="button"
                    class="icon-btn"
                    title="Hide panel"
                    @click="workspace.togglePanel(activeRightTop)"
                  >
                    ×
                  </button>
                </div>
              </div>
              <div class="dock-content">
                <div v-if="activeRightTop === 'aiStudio'" class="ai-stack">
                  <AiAssistantPanel />
                  <StemsPanel />
                </div>
                <StudioTimeline v-else-if="activeRightTop === 'playlist'" docked />
                <div v-else-if="activeRightTop === 'channelRack'" class="placeholder-dock">
                  <h3>Channel Rack &amp; Step Sequencer</h3>
                  <p class="muted">
                    {{ store.tracks.length }} track(s) loaded. Full step sequencer lands in DAW
                    Phase 2.
                  </p>
                </div>
                <div v-else-if="activeRightTop === 'mixer'" class="placeholder-dock">
                  <h3>Mixer Console</h3>
                  <p class="muted">Full 16-insert Mixer &amp; FX rack land in DAW Phase 4.</p>
                </div>
                <div v-else-if="activeRightTop === 'pianoRoll'" class="piano-dock">
                  <PianoRoll
                    v-if="
                      store.selectedClipContext && store.selectedClipContext.track.kind === 'midi'
                    "
                    :clip="store.selectedClipContext.clip"
                    @toggle-note="
                      store.toggleMidiNote(
                        store.selectedClipContext.clip.id,
                        $event.pitch,
                        $event.start,
                        $event.duration,
                        $event.velocity,
                      )
                    "
                  />
                  <p v-else class="muted">Select a MIDI clip in the Playlist to edit notes.</p>
                </div>
              </div>
            </section>
          </div>

          <div
            v-if="hasTopRow && hasBottomRow"
            class="resize-handle horizontal"
            role="separator"
            aria-orientation="horizontal"
            aria-label="Resize bottom panel"
            @pointerdown.prevent="startVerticalResize"
          />

          <!-- Bottom Dock Group -->
          <section
            v-if="hasBottomRow && activeBottom"
            class="dock-pane bottom-pane"
            style="flex: 1 1 0%"
            data-zone="bottom"
            @dragover.prevent
            @drop="onZoneDrop('bottom')"
          >
            <div class="dock-header">
              <div class="tab-strip" role="tablist" aria-label="Bottom workspace tabs">
                <button
                  v-for="tabId in bottomTabs"
                  :key="tabId"
                  type="button"
                  role="tab"
                  draggable="true"
                  class="dock-tab"
                  :class="{ active: activeBottom === tabId }"
                  :aria-selected="activeBottom === tabId"
                  :style="{ '--tab-accent': PANEL_META[tabId].accent }"
                  @dragstart="onTabDragStart(tabId)"
                  @click="workspace.setActiveTab('bottom', tabId)"
                >
                  {{ PANEL_META[tabId].label }}
                </button>
              </div>
              <div class="dock-controls">
                <button
                  type="button"
                  class="icon-btn"
                  title="Move active tab to another dock zone"
                  @click="cycleMovePanel(activeBottom, 'bottom')"
                >
                  ⇄
                </button>
                <button
                  type="button"
                  class="icon-btn"
                  title="Maximize panel"
                  @click="workspace.toggleMaximize(activeBottom)"
                >
                  ⤢
                </button>
                <button
                  type="button"
                  class="icon-btn"
                  title="Hide panel"
                  @click="workspace.togglePanel(activeBottom)"
                >
                  ×
                </button>
              </div>
            </div>
            <div class="dock-content">
              <div v-if="activeBottom === 'pianoRoll'" class="piano-dock">
                <template v-if="store.selectedClipContext">
                  <div class="clip-inspector">
                    <label class="inspector-field wide">
                      <span>Clip name</span>
                      <input
                        :value="store.selectedClipContext.clip.name"
                        type="text"
                        maxlength="120"
                        @input="
                          store.updateClipMeta(store.selectedClipContext.clip.id, {
                            name: ($event.target as HTMLInputElement).value,
                          })
                        "
                      />
                    </label>
                    <label class="inspector-field">
                      <span>Start beat</span>
                      <input
                        :value="store.selectedClipContext.clip.start_beat"
                        type="number"
                        min="0"
                        step="1"
                        @input="
                          store.updateClipMeta(store.selectedClipContext.clip.id, {
                            start_beat: Math.max(
                              0,
                              Number(($event.target as HTMLInputElement).value),
                            ),
                          })
                        "
                      />
                    </label>
                    <label class="inspector-field">
                      <span>Length</span>
                      <input
                        :value="store.selectedClipContext.clip.length_beats"
                        type="number"
                        min="1"
                        max="256"
                        step="1"
                        @input="
                          store.updateClipMeta(store.selectedClipContext.clip.id, {
                            length_beats: Math.max(
                              1,
                              Number(($event.target as HTMLInputElement).value),
                            ),
                          })
                        "
                      />
                    </label>
                    <button
                      type="button"
                      class="btn danger small-btn"
                      @click="
                        store.deleteClip(
                          store.selectedClipContext.track.id,
                          store.selectedClipContext.clip.id,
                        )
                      "
                    >
                      Delete clip
                    </button>
                  </div>

                  <PianoRoll
                    v-if="store.selectedClipContext.track.kind === 'midi'"
                    :clip="store.selectedClipContext.clip"
                    @toggle-note="
                      store.toggleMidiNote(
                        store.selectedClipContext.clip.id,
                        $event.pitch,
                        $event.start,
                        $event.duration,
                        $event.velocity,
                      )
                    "
                  />
                  <div v-else class="audio-editor">
                    <div class="audio-inputs">
                      <label class="inspector-field wide">
                        <span>Audio URL / storage path</span>
                        <input
                          :value="store.selectedClipContext.clip.storage_path ?? ''"
                          type="text"
                          placeholder="https://... or upload local file"
                          @input="
                            store.updateClipMeta(store.selectedClipContext.clip.id, {
                              storage_path: ($event.target as HTMLInputElement).value || null,
                            })
                          "
                        />
                      </label>
                      <label class="inspector-field">
                        <span>Load local file</span>
                        <input
                          type="file"
                          accept="audio/*"
                          @change="handleAudioFileChange(store.selectedClipContext.clip.id, $event)"
                        />
                      </label>
                    </div>
                    <AudioWaveform
                      :audio-url="
                        store.localAudioUrls[store.selectedClipContext.clip.id] ??
                        store.selectedClipContext.clip.storage_path
                      "
                    />
                  </div>
                </template>
                <p v-else class="muted">Select a clip in the Playlist to edit notes or audio.</p>
              </div>
              <div v-else-if="activeBottom === 'mixer'" class="placeholder-dock">
                <h3>Mixer Console</h3>
                <p class="muted">
                  16 stereo inserts, 6-slot reorderable FX rack, Sends, AudioWorklet peak/RMS
                  meters, and WAV bounce arrive in DAW Phase 4.
                </p>
              </div>
              <div v-else-if="activeBottom === 'channelRack'" class="placeholder-dock">
                <h3>Channel Rack &amp; Step Sequencer</h3>
                <p class="muted">
                  {{ store.tracks.length }} track(s) loaded. Full 16/32/64-step sequencer and
                  built-in kits arrive in DAW Phase 2.
                </p>
              </div>
              <StudioTimeline v-else-if="activeBottom === 'playlist'" docked />
              <div v-else-if="activeBottom === 'aiStudio'" class="ai-stack">
                <AiAssistantPanel />
                <StemsPanel />
              </div>
            </div>
          </section>
        </template>
      </div>
    </div>
  </div>
</template>

<style scoped>
.daw-shell {
  display: flex;
  flex-direction: column;
  height: calc(100vh - 52px);
  min-height: 620px;
  background: var(--daw-bg);
  color: var(--daw-text);
  overflow: hidden;
}

.studio-error {
  margin: 0.5rem 0.85rem 0;
}

.daw-main {
  flex: 1 1 auto;
  display: flex;
  min-height: 0;
  overflow: hidden;
}

.browser-drawer {
  flex: 0 0 auto;
  display: flex;
  flex-direction: column;
  background: var(--daw-surface);
  border-right: 1px solid var(--daw-border);
  min-width: 180px;
  max-width: 420px;
  overflow: hidden;
}

.drawer-body {
  flex: 1 1 auto;
  overflow-y: auto;
  padding: 0.75rem;
  display: grid;
  gap: 1rem;
  align-content: start;
}

.browser-section {
  display: grid;
  gap: 0.45rem;
}

.browser-heading {
  font-size: 0.72rem;
  font-weight: 700;
  text-transform: uppercase;
  letter-spacing: 0.06em;
  color: var(--daw-muted);
}

.browser-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: grid;
  gap: 0.3rem;
}

.browser-item {
  display: flex;
  align-items: center;
  gap: 0.4rem;
  padding: 0.3rem 0.45rem;
  border-radius: 5px;
  background: var(--daw-panel);
  border: 1px solid var(--daw-border);
  font-size: 0.78rem;
}

.kind-badge {
  font-size: 0.62rem;
  font-weight: 700;
  text-transform: uppercase;
  padding: 0.1rem 0.3rem;
  border-radius: 3px;
  background: rgba(45, 212, 191, 0.16);
  color: var(--daw-teal);
}

.kind-badge[data-kind="audio"] {
  background: rgba(56, 189, 248, 0.16);
  color: var(--daw-sky);
}

.truncate {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.drawer-actions {
  display: flex;
  gap: 0.4rem;
  flex-wrap: wrap;
}

.small-btn {
  padding: 0.28rem 0.55rem;
  font-size: 0.75rem;
}

.small-text {
  font-size: 0.78rem;
}

.shortcut-list {
  margin: 0;
  display: grid;
  gap: 0.3rem;
  font-size: 0.74rem;
}

.shortcut-list > div {
  display: flex;
  justify-content: space-between;
  gap: 0.5rem;
}

.shortcut-list dt {
  font-family: var(--daw-mono);
  color: var(--daw-teal);
}

.shortcut-list dd {
  margin: 0;
  color: var(--daw-muted);
}

.dock-workspace {
  flex: 1 1 auto;
  display: flex;
  flex-direction: column;
  min-width: 0;
  min-height: 0;
  overflow: hidden;
}

.dock-top-row {
  display: flex;
  min-height: 180px;
  overflow: hidden;
}

.dock-pane {
  display: flex;
  flex-direction: column;
  min-width: 0;
  min-height: 0;
  background: var(--daw-panel);
  overflow: hidden;
}

.dock-pane.maximized {
  flex: 1 1 auto;
}

.dock-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.5rem;
  height: 34px;
  padding: 0 0.55rem;
  background: var(--daw-surface);
  border-bottom: 1px solid var(--daw-border);
  flex-shrink: 0;
}

.dock-title {
  display: inline-flex;
  align-items: center;
  gap: 0.45rem;
  font-size: 0.78rem;
  font-weight: 700;
  letter-spacing: 0.02em;
}

.dock-title::before {
  content: "";
  width: 7px;
  height: 7px;
  border-radius: 999px;
  background: var(--dot-color, var(--daw-teal));
}

.tab-strip {
  display: flex;
  align-items: center;
  gap: 0.25rem;
  overflow-x: auto;
}

.dock-tab {
  height: 26px;
  padding: 0 0.6rem;
  border: 1px solid transparent;
  border-radius: 5px;
  background: transparent;
  color: var(--daw-muted);
  font-size: 0.76rem;
  font-weight: 600;
  cursor: pointer;
  white-space: nowrap;
}

.dock-tab.active {
  background: var(--daw-panel-alt);
  border-color: var(--daw-border-strong);
  border-top: 2px solid var(--tab-accent, var(--daw-teal));
  color: var(--daw-text);
}

.dock-controls {
  display: inline-flex;
  align-items: center;
  gap: 0.2rem;
}

.icon-btn {
  height: 24px;
  min-width: 24px;
  padding: 0 0.35rem;
  border: 1px solid var(--daw-border);
  border-radius: 4px;
  background: var(--daw-panel);
  color: var(--daw-text-dim);
  font-size: 0.74rem;
  cursor: pointer;
}

.icon-btn:hover {
  background: var(--daw-panel-alt);
  color: var(--daw-text);
}

.dock-content {
  flex: 1 1 auto;
  overflow: auto;
  padding: 0.75rem;
  min-height: 0;
}

.resize-handle {
  flex: 0 0 auto;
  background: var(--daw-border);
  transition: background-color 120ms ease;
  z-index: 5;
}

.resize-handle:hover {
  background: var(--daw-teal);
}

.resize-handle.vertical {
  width: 5px;
  cursor: col-resize;
}

.resize-handle.horizontal {
  height: 5px;
  cursor: row-resize;
}

.ai-stack,
.piano-dock,
.audio-editor {
  display: grid;
  gap: 0.85rem;
}

.clip-inspector,
.audio-inputs {
  display: flex;
  align-items: center;
  gap: 0.75rem;
  flex-wrap: wrap;
}

.inspector-field {
  display: inline-flex;
  align-items: center;
  gap: 0.35rem;
  font-size: 0.78rem;
  color: var(--daw-text-dim);
}

.inspector-field input {
  width: 72px;
  height: 30px;
  padding: 0 0.45rem;
  border: 1px solid var(--daw-border-strong);
  border-radius: 5px;
  background: var(--daw-input);
  color: var(--daw-text);
  font: inherit;
}

.inspector-field.wide input {
  width: 210px;
}

.placeholder-dock {
  padding: 0.75rem;
  border: 1px dashed var(--daw-border-strong);
  border-radius: 8px;
  background: rgba(17, 20, 27, 0.55);
}

.placeholder-dock h3 {
  margin: 0 0 0.4rem;
  font-size: 0.95rem;
}

@media (max-width: 900px) {
  .daw-shell {
    height: auto;
    overflow: visible;
  }

  .daw-main,
  .dock-top-row {
    flex-direction: column;
  }

  .browser-drawer {
    width: 100% !important;
    max-width: none;
  }

  .resize-handle {
    display: none;
  }
}
</style>

<script setup lang="ts">
import { computed, onBeforeUnmount, ref } from "vue";

import { downloadDawWav } from "../lib/audio/offlineBounce";
import {
  type MidiInputDeviceInfo,
  type ParsedMidiEvent,
  isWebMidiSupported,
  webMidiController,
} from "../lib/audio/webMidi";
import { exportMusicXml, type MidiNote } from "../lib/api";
import { downloadSongMidi } from "../lib/midiExport";
import { useAuthStore } from "../stores/auth";
import { useDawStore } from "../stores/daw";
import { useTimelineStore } from "../stores/timeline";
import {
  PANEL_META,
  type SnapGridValue,
  type WorkspacePanelId,
  type WorkspacePresetId,
  useWorkspaceStore,
} from "../stores/workspace";

const emit = defineEmits<{
  (e: "back"): void;
}>();

const store = useTimelineStore();
const daw = useDawStore();
const workspace = useWorkspaceStore();
const auth = useAuthStore();

const panelOrder: WorkspacePanelId[] = [
  "browser",
  "playlist",
  "channelRack",
  "pianoRoll",
  "mixer",
  "aiStudio",
];

const snapOptions: Array<{ value: SnapGridValue; label: string }> = [
  { value: "line", label: "Line" },
  { value: "1/4", label: "1/4" },
  { value: "1/8", label: "1/8" },
  { value: "1/16", label: "1/16" },
  { value: "1/32", label: "1/32" },
  { value: "triplet", label: "Triplet" },
  { value: "none", label: "None" },
];

const lcdPosition = computed(() => {
  const bpb = store.beatsPerBar;
  const totalBeats = Math.max(0, store.playheadBeat);
  const bar = Math.floor(totalBeats / bpb) + 1;
  const beatInBar = Math.floor(totalBeats % bpb) + 1;
  const step = Math.floor((totalBeats - Math.floor(totalBeats)) * 4) + 1;
  return `${String(bar).padStart(3, "0")}:${beatInBar}:${step}`;
});

const isAnyPlaying = computed(() => store.isPlaying || daw.isPlayingDaw);
const isSaving = computed(() => store.saving || daw.saving);
const isDirty = computed(() => store.dirty || daw.dirty);
const exportingWav = ref(false);

const midiSupported = isWebMidiSupported();
const midiConnected = ref(false);
const midiDevices = ref<MidiInputDeviceInfo[]>([]);
const selectedMidiDeviceId = ref<string | null>(null);
const midiOverdubArmed = ref(false);

function handleMidiEvent(event: ParsedMidiEvent): void {
  if (event.type === "noteon") {
    const channelId = daw.selectedChannelId ?? daw.channels[0]?.id ?? null;
    if (channelId) {
      daw.auditionChannel(channelId, event.note);
    }
    if (midiOverdubArmed.value) {
      daw.recordMidiNoteOverdub(event.note, event.velocity);
    }
  }
}

async function handleConnectMidi(): Promise<void> {
  if (!midiSupported) return;
  const result = await webMidiController.connect({
    onEvent: handleMidiEvent,
    onDevicesChange: (devices) => {
      midiDevices.value = devices;
      selectedMidiDeviceId.value = webMidiController.getSelectedInputId();
    },
  });
  midiConnected.value = result.supported && !result.error;
  if (midiConnected.value) {
    midiDevices.value = result.devices;
    selectedMidiDeviceId.value = webMidiController.getSelectedInputId();
  }
}

function handleMidiDeviceChange(event: Event): void {
  const value = (event.target as HTMLSelectElement).value || null;
  selectedMidiDeviceId.value = value;
  webMidiController.selectInput(value);
}

onBeforeUnmount(() => {
  if (midiConnected.value) {
    webMidiController.dispose();
  }
});

function handleBack(): void {
  daw.reset();
  store.closeStudio();
  emit("back");
}

async function handleTogglePlay(): Promise<void> {
  if (store.playbackMode === "pat") {
    if (store.isPlaying) {
      store.stopPlayback();
    }
    await daw.togglePatternPlayback();
  } else {
    if (store.isPlaying) {
      store.stopPlayback();
    }
    await daw.toggleSongPlayback();
  }
}

function handleExportMidi(): void {
  if (store.project && daw.channels.length > 0 && daw.patterns.length > 0) {
    downloadSongMidi(
      store.project.title,
      store.project.bpm,
      store.project.time_signature,
      daw.playlistLanes,
      daw.patterns,
      daw.channels,
      store.project.swing ?? 0,
    );
    return;
  }
  store.exportMidi();
}

function downloadTextFile(filename: string, content: string, mime: string): void {
  const blob = new Blob([content], { type: mime });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  link.click();
  URL.revokeObjectURL(url);
}

function collectProjectNotes(): MidiNote[] {
  const notes: MidiNote[] = [];
  for (const pattern of daw.patterns) {
    for (const data of Object.values(pattern.channel_data)) {
      notes.push(...(data.notes ?? []));
    }
  }
  return notes;
}

function handleExportJson(): void {
  if (!store.project) return;
  const payload = {
    product: "Musicly",
    project: store.project,
    channels: daw.channels,
    patterns: daw.patterns,
    playlist_lanes: daw.playlistLanes,
    mixer_inserts: daw.mixerInserts,
    automation_clips: daw.automationClips,
  };
  const safe = store.project.title.replace(/[^\w.-]+/g, "-") || "musicly-project";
  downloadTextFile(`${safe}.json`, JSON.stringify(payload, null, 2), "application/json");
}

async function handleExportMusicXml(): Promise<void> {
  if (!store.project) return;
  try {
    const result = await exportMusicXml(auth.accessToken ?? "", {
      title: store.project.title,
      bpm: store.project.bpm,
      key: store.project.key,
      time_signature: store.project.time_signature,
      notes: collectProjectNotes(),
    });
    downloadTextFile(result.filename, result.musicxml, "application/vnd.recordare.musicxml+xml");
  } catch (err) {
    store.error = err instanceof Error ? err.message : "Failed to export MusicXML.";
  }
}

async function handleExportWav(): Promise<void> {
  if (!store.project || exportingWav.value) return;
  exportingWav.value = true;
  try {
    await downloadDawWav(store.project.title, {
      mode: store.playbackMode,
      bpm: store.project.bpm,
      swing: store.project.swing ?? 0,
      channels: daw.channels,
      patterns: daw.patterns,
      activePattern: daw.activePattern,
      playlistLanes: daw.playlistLanes,
      mixerInserts: daw.mixerInserts,
      automationClips: daw.automationClips,
    });
  } catch (err) {
    store.error = err instanceof Error ? err.message : "Failed to export WAV.";
  } finally {
    exportingWav.value = false;
  }
}

async function handleSaveAll(): Promise<void> {
  await store.saveTimeline();
  await daw.saveProjectDaw();
}

function handleUndo(): void {
  if (daw.canUndoDaw) {
    daw.undoDaw();
  } else {
    store.undo();
  }
}

function handleRedo(): void {
  if (daw.canRedoDaw) {
    daw.redoDaw();
  } else {
    store.redo();
  }
}

function handlePresetChange(event: Event): void {
  const value = (event.target as HTMLSelectElement).value as WorkspacePresetId;
  if (value !== "custom") {
    workspace.applyPreset(value);
    store.dirty = true;
  }
}

function handlePanelToggle(panelId: WorkspacePanelId): void {
  workspace.togglePanel(panelId);
  store.dirty = true;
}

function handleSnapChange(event: Event): void {
  workspace.setSnapGrid((event.target as HTMLSelectElement).value as SnapGridValue);
}
</script>

<template>
  <header v-if="store.project" class="transport-shell" aria-label="DAW transport bar">
    <div class="bar-section project-section">
      <button type="button" class="btn ghost compact" @click="handleBack">← Projects</button>
      <div class="project-meta">
        <h2 class="project-title">{{ store.project.title }}</h2>
        <span class="project-sub">
          {{ store.project.key }} · {{ store.project.time_signature }}
        </span>
      </div>
    </div>

    <div class="bar-section playback-section">
      <button
        type="button"
        class="mode-pill"
        :data-mode="store.playbackMode"
        title="Toggle PAT / SONG mode (L)"
        @click="store.togglePlaybackMode()"
      >
        {{ store.playbackMode === "pat" ? "PAT" : "SONG" }}
      </button>

      <button
        type="button"
        class="btn primary compact"
        title="Play / Stop (Space)"
        @click="handleTogglePlay"
      >
        {{ isAnyPlaying ? "Stop" : "Play" }}
      </button>

      <div class="lcd-display" title="Bar : Beat : Step">
        <span class="lcd-value">{{ lcdPosition }}</span>
        <span class="lcd-sub">BEAT {{ store.playheadBeat.toFixed(1) }}</span>
      </div>

      <label class="ctrl-chip" title="Tempo (BPM)">
        <span>BPM</span>
        <input
          :value="store.project.bpm"
          type="number"
          min="20"
          max="300"
          aria-label="BPM"
          @input="store.updateProjectBpm(Number(($event.target as HTMLInputElement).value))"
        />
      </label>

      <button
        type="button"
        class="btn ghost compact"
        title="Tap repeatedly to set BPM"
        @click="store.tapTempo()"
      >
        Tap
      </button>

      <button
        type="button"
        class="led-btn"
        :class="{ active: store.metronomeEnabled }"
        title="Metronome click (M)"
        @click="store.toggleMetronome()"
      >
        Click
      </button>

      <label class="led-check" title="Loop playback">
        <input v-model="store.loopEnabled" type="checkbox" />
        <span>Loop</span>
      </label>

      <label class="ctrl-chip" title="Loop length in bars">
        <span>Bars</span>
        <input
          :value="Math.round(store.loopEndBeat / store.beatsPerBar)"
          type="number"
          min="1"
          max="64"
          aria-label="Bars"
          @input="
            store.loopEndBeat = Math.max(
              store.beatsPerBar,
              Number(($event.target as HTMLInputElement).value) * store.beatsPerBar,
            )
          "
        />
      </label>

      <label class="ctrl-chip" title="Snap grid">
        <span>Snap</span>
        <select :value="workspace.snapGrid" aria-label="Snap grid" @change="handleSnapChange">
          <option v-for="opt in snapOptions" :key="opt.value" :value="opt.value">
            {{ opt.label }}
          </option>
        </select>
      </label>
    </div>

    <div class="bar-section layout-section">
      <div class="undo-group">
        <button
          type="button"
          class="btn ghost compact"
          :disabled="!store.canUndo && !daw.canUndoDaw"
          title="Undo (Ctrl/Cmd+Z)"
          @click="handleUndo"
        >
          Undo
        </button>
        <button
          type="button"
          class="btn ghost compact"
          :disabled="!store.canRedo && !daw.canRedoDaw"
          title="Redo (Ctrl/Cmd+Shift+Z)"
          @click="handleRedo"
        >
          Redo
        </button>
      </div>

      <label class="ctrl-chip" title="Workspace layout preset">
        <span>Layout</span>
        <select :value="workspace.preset" aria-label="Layout preset" @change="handlePresetChange">
          <option value="arrangement">Arrangement</option>
          <option value="beatMaker">Beat Maker</option>
          <option value="mixing">Mixing</option>
          <option value="aiCoWrite">AI Co-Write</option>
          <option v-if="workspace.preset === 'custom'" value="custom">Custom</option>
        </select>
      </label>

      <div class="panel-toggles" role="group" aria-label="Workspace panels">
        <button
          v-for="panelId in panelOrder"
          :key="panelId"
          type="button"
          class="panel-pill"
          :class="{
            active:
              panelId === 'browser' ? workspace.leftDrawerOpen : workspace.visiblePanels[panelId],
          }"
          :style="{ '--pill-accent': PANEL_META[panelId].accent }"
          :title="`${PANEL_META[panelId].label} (${PANEL_META[panelId].shortcut})`"
          @click="handlePanelToggle(panelId)"
        >
          {{ PANEL_META[panelId].shortLabel }}
        </button>
      </div>
    </div>

    <div class="bar-section actions-section">
      <div v-if="midiSupported" class="midi-group" data-testid="web-midi-controls">
        <button
          v-if="!midiConnected"
          type="button"
          class="btn ghost compact"
          data-testid="midi-connect-btn"
          title="Connect a Web MIDI controller"
          @click="handleConnectMidi"
        >
          MIDI
        </button>
        <template v-else>
          <select
            class="midi-select"
            aria-label="MIDI input device"
            :value="selectedMidiDeviceId ?? ''"
            @change="handleMidiDeviceChange"
          >
            <option value="">All MIDI ({{ midiDevices.length }})</option>
            <option v-for="dev in midiDevices" :key="dev.id" :value="dev.id">
              {{ dev.name }}
            </option>
          </select>
          <button
            type="button"
            class="btn ghost compact midi-rec-btn"
            :class="{ armed: midiOverdubArmed }"
            data-testid="midi-overdub-btn"
            title="Toggle MIDI note overdub into active pattern"
            @click="midiOverdubArmed = !midiOverdubArmed"
          >
            {{ midiOverdubArmed ? "● Rec" : "○ Rec" }}
          </button>
        </template>
      </div>

      <button type="button" class="btn secondary compact" @click="handleExportMidi">
        Export .mid
      </button>
      <button
        type="button"
        class="btn secondary compact"
        data-testid="export-musicxml-btn"
        @click="handleExportMusicXml"
      >
        MusicXML
      </button>
      <button
        type="button"
        class="btn secondary compact"
        data-testid="export-json-btn"
        @click="handleExportJson"
      >
        JSON
      </button>
      <button
        type="button"
        class="btn secondary compact"
        data-testid="export-wav-btn"
        :disabled="exportingWav"
        title="Bounce current arrangement or pattern to 16-bit stereo WAV"
        @click="handleExportWav"
      >
        {{ exportingWav ? "Bouncing…" : "Export WAV" }}
      </button>
      <button
        type="button"
        class="btn primary compact"
        :disabled="isSaving"
        title="Save project & workspace (Ctrl/Cmd+S)"
        @click="handleSaveAll"
      >
        {{ isSaving ? "Saving…" : isDirty ? "Save*" : "Saved" }}
      </button>
    </div>
  </header>
</template>

<style scoped>
.transport-shell {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 0.55rem 0.85rem;
  padding: 0.55rem 0.85rem;
  background: var(--daw-surface);
  border-bottom: 1px solid var(--daw-border);
}

.bar-section {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 0.45rem;
}

.project-meta {
  display: flex;
  flex-direction: column;
  line-height: 1.15;
}

.project-title {
  margin: 0;
  font-size: 0.92rem;
  font-weight: 650;
  color: var(--daw-text);
}

.project-sub {
  font-size: 0.72rem;
  color: var(--daw-muted);
}

.compact {
  padding: 0.3rem 0.6rem;
  font-size: 0.78rem;
  height: 30px;
}

.mode-pill {
  height: 30px;
  min-width: 52px;
  padding: 0 0.5rem;
  border-radius: 5px;
  border: 1px solid var(--daw-border-strong);
  background: var(--daw-panel-alt);
  color: var(--daw-teal);
  font-family: var(--daw-mono);
  font-size: 0.72rem;
  font-weight: 700;
  letter-spacing: 0.06em;
  cursor: pointer;
}

.mode-pill[data-mode="pat"] {
  border-color: var(--daw-amber);
  color: var(--daw-amber);
  background: rgba(245, 158, 11, 0.12);
}

.lcd-display {
  display: flex;
  flex-direction: column;
  justify-content: center;
  padding: 0.15rem 0.55rem;
  height: 30px;
  min-width: 86px;
  border: 1px solid var(--daw-border-strong);
  border-radius: 5px;
  background: #090c11;
  font-family: var(--daw-mono);
  line-height: 1;
}

.lcd-value {
  font-size: 0.82rem;
  font-weight: 700;
  color: var(--daw-teal);
}

.lcd-sub {
  font-size: 0.6rem;
  color: var(--daw-muted);
  margin-top: 2px;
}

.ctrl-chip {
  display: inline-flex;
  align-items: center;
  gap: 0.3rem;
  font-size: 0.72rem;
  color: var(--daw-text-dim);
}

.ctrl-chip input,
.ctrl-chip select {
  height: 30px;
  padding: 0 0.4rem;
  border: 1px solid var(--daw-border-strong);
  border-radius: 5px;
  background: var(--daw-input);
  color: var(--daw-text);
  font-family: var(--daw-mono);
  font-size: 0.76rem;
}

.ctrl-chip input {
  width: 58px;
}

.led-btn {
  height: 30px;
  padding: 0 0.55rem;
  border-radius: 5px;
  border: 1px solid var(--daw-border-strong);
  background: var(--daw-panel-alt);
  color: var(--daw-text-dim);
  font-size: 0.75rem;
  font-weight: 600;
  cursor: pointer;
}

.led-btn.active {
  border-color: var(--daw-amber);
  background: rgba(245, 158, 11, 0.16);
  color: #fde68a;
}

.led-check {
  display: inline-flex;
  align-items: center;
  gap: 0.25rem;
  font-size: 0.76rem;
  color: var(--daw-text-dim);
  cursor: pointer;
}

.undo-group,
.panel-toggles {
  display: inline-flex;
  align-items: center;
  gap: 0.25rem;
}

.panel-pill {
  height: 28px;
  padding: 0 0.5rem;
  border-radius: 5px;
  border: 1px solid var(--daw-border);
  background: var(--daw-panel);
  color: var(--daw-muted);
  font-size: 0.72rem;
  font-weight: 600;
  cursor: pointer;
}

.panel-pill.active {
  border-color: var(--pill-accent, var(--daw-teal));
  color: var(--daw-text);
  background: var(--daw-panel-alt);
}

.midi-group {
  display: inline-flex;
  align-items: center;
  gap: 0.25rem;
}

.midi-select {
  height: 28px;
  max-width: 130px;
  padding: 0 0.35rem;
  border-radius: 5px;
  border: 1px solid var(--daw-border);
  background: var(--daw-panel);
  color: var(--daw-text);
  font-size: 0.72rem;
}

.midi-rec-btn.armed {
  border-color: #ef4444;
  color: #fca5a5;
  background: rgba(239, 68, 68, 0.16);
}
</style>

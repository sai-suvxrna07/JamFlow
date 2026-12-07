<script setup lang="ts">
import { computed } from "vue";

import { useTimelineStore } from "../stores/timeline";
import AiAssistantPanel from "./AiAssistantPanel.vue";
import AudioWaveform from "./AudioWaveform.vue";
import PianoRoll from "./PianoRoll.vue";
import StemsPanel from "./StemsPanel.vue";
import VocalRecorderPanel from "./VocalRecorderPanel.vue";

const props = withDefaults(
  defineProps<{
    docked?: boolean;
  }>(),
  {
    docked: false,
  },
);

const emit = defineEmits<{
  (e: "back"): void;
}>();

const store = useTimelineStore();

const totalBeats = computed(() => {
  let maxBeat = Math.max(16, store.loopEndBeat);
  for (const track of store.tracks) {
    for (const clip of track.clips) {
      maxBeat = Math.max(maxBeat, clip.start_beat + clip.length_beats);
    }
  }
  return Math.ceil(maxBeat / 4) * 4;
});

function clipStyle(startBeat: number, lengthBeats: number): Record<string, string> {
  const left = (startBeat / totalBeats.value) * 100;
  const width = Math.max(4, (lengthBeats / totalBeats.value) * 100);
  return {
    left: `${left}%`,
    width: `${width}%`,
  };
}

function playheadStyle(): Record<string, string> {
  const pct = Math.min(100, (store.playheadBeat / totalBeats.value) * 100);
  return { left: `${pct}%` };
}

function handleAudioFileChange(clipId: string, event: Event): void {
  const input = event.target as HTMLInputElement;
  const file = input.files?.[0];
  if (file) {
    store.attachLocalAudioFile(clipId, file);
  }
}

function handleBack(): void {
  store.closeStudio();
  emit("back");
}
</script>

<template>
  <section v-if="store.project" class="studio">
    <div v-if="!props.docked" class="card transport-bar">
      <div class="transport-group">
        <button type="button" class="btn ghost" @click="handleBack">← Projects</button>
        <div>
          <h2 class="project-title">{{ store.project.title }}</h2>
          <span class="muted">{{ store.project.key }} · {{ store.project.time_signature }}</span>
        </div>
      </div>

      <div class="transport-group">
        <button type="button" class="btn primary" @click="store.togglePlayback()">
          {{ store.isPlaying ? "Stop" : "Play" }}
        </button>

        <label class="compact-field">
          <span>BPM</span>
          <input
            :value="store.project.bpm"
            type="number"
            min="20"
            max="300"
            @input="store.updateProjectBpm(Number(($event.target as HTMLInputElement).value))"
          />
        </label>

        <label class="checkbox-field">
          <input v-model="store.loopEnabled" type="checkbox" />
          <span>Loop</span>
        </label>

        <label class="compact-field">
          <span>Bars</span>
          <input
            :value="Math.round(store.loopEndBeat / 4)"
            type="number"
            min="1"
            max="64"
            @input="
              store.loopEndBeat = Math.max(4, Number(($event.target as HTMLInputElement).value) * 4)
            "
          />
        </label>

        <span class="beat-readout">Beat {{ store.playheadBeat.toFixed(1) }}</span>
      </div>

      <div class="transport-group">
        <button type="button" class="btn secondary" @click="store.exportMidi()">Export .mid</button>
        <button
          type="button"
          class="btn primary"
          :disabled="store.saving"
          @click="store.saveTimeline()"
        >
          {{ store.saving ? "Saving…" : store.dirty ? "Save*" : "Saved" }}
        </button>
      </div>
    </div>

    <p v-if="!props.docked && store.error" class="feedback error" role="alert">{{ store.error }}</p>

    <AiAssistantPanel v-if="!props.docked" />

    <StemsPanel v-if="!props.docked" />

    <VocalRecorderPanel v-if="!props.docked" />

    <div class="card tracks-card">
      <div class="tracks-toolbar">
        <h3>Tracks ({{ store.tracks.length }})</h3>
        <div class="transport-group">
          <button type="button" class="btn secondary" @click="store.addTrack('midi')">
            + MIDI Track
          </button>
          <button type="button" class="btn secondary" @click="store.addTrack('audio')">
            + Audio Track
          </button>
        </div>
      </div>

      <p v-if="store.tracks.length === 0" class="muted">
        Add a MIDI or Audio track to start arranging on the timeline.
      </p>

      <div v-else class="track-list">
        <div v-for="track in store.tracks" :key="track.id" class="track-row">
          <div class="track-controls">
            <div class="track-head">
              <span class="kind-tag" :data-kind="track.kind">{{ track.kind }}</span>
              <input
                :value="track.name"
                class="track-name"
                type="text"
                maxlength="120"
                @input="
                  store.updateTrackMix(track.id, {
                    name: ($event.target as HTMLInputElement).value,
                  })
                "
              />
            </div>

            <div class="mixer-row">
              <button
                type="button"
                class="mix-btn"
                :class="{ active: track.muted }"
                title="Mute track"
                @click="store.updateTrackMix(track.id, { muted: !track.muted })"
              >
                M
              </button>
              <button
                type="button"
                class="mix-btn solo"
                :class="{ active: track.solo }"
                title="Solo track"
                @click="store.updateTrackMix(track.id, { solo: !track.solo })"
              >
                S
              </button>
              <input
                :value="track.gain"
                type="range"
                min="0"
                max="2"
                step="0.05"
                title="Track gain"
                @input="
                  store.updateTrackMix(track.id, {
                    gain: Number(($event.target as HTMLInputElement).value),
                  })
                "
              />
              <span class="gain-label">{{ Math.round(track.gain * 100) }}%</span>
            </div>

            <div class="track-actions">
              <button type="button" class="btn ghost small" @click="store.addClip(track.id)">
                + Clip
              </button>
              <button type="button" class="btn danger small" @click="store.deleteTrack(track.id)">
                Remove
              </button>
            </div>
          </div>

          <div class="lane">
            <div v-if="store.isPlaying" class="playhead" :style="playheadStyle()" />
            <button
              v-for="clip in track.clips"
              :key="clip.id"
              type="button"
              class="clip-block"
              :class="{
                selected: store.selectedClipId === clip.id,
                audio: track.kind === 'audio',
              }"
              :style="clipStyle(clip.start_beat, clip.length_beats)"
              @click="store.selectedClipId = clip.id"
            >
              <span class="clip-title">{{ clip.name }}</span>
              <span class="clip-meta"
                >{{ clip.start_beat }}–{{ clip.start_beat + clip.length_beats }}b</span
              >
            </button>
          </div>
        </div>
      </div>
    </div>

    <div v-if="!props.docked && store.selectedClipContext" class="card editor-card">
      <div class="clip-inspector">
        <label class="compact-field wide">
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
        <label class="compact-field">
          <span>Start beat</span>
          <input
            :value="store.selectedClipContext.clip.start_beat"
            type="number"
            min="0"
            step="1"
            @input="
              store.updateClipMeta(store.selectedClipContext.clip.id, {
                start_beat: Math.max(0, Number(($event.target as HTMLInputElement).value)),
              })
            "
          />
        </label>
        <label class="compact-field">
          <span>Length (beats)</span>
          <input
            :value="store.selectedClipContext.clip.length_beats"
            type="number"
            min="1"
            max="256"
            step="1"
            @input="
              store.updateClipMeta(store.selectedClipContext.clip.id, {
                length_beats: Math.max(1, Number(($event.target as HTMLInputElement).value)),
              })
            "
          />
        </label>
        <button
          type="button"
          class="btn danger small"
          @click="
            store.deleteClip(store.selectedClipContext.track.id, store.selectedClipContext.clip.id)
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
          <label class="compact-field wide">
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
          <label class="compact-field">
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
    </div>
  </section>
</template>

<style scoped>
.studio {
  display: grid;
  gap: 1.25rem;
}

.transport-bar {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 1rem;
  flex-wrap: wrap;
}

.transport-group {
  display: flex;
  align-items: center;
  gap: 0.65rem;
  flex-wrap: wrap;
}

.project-title {
  margin: 0;
  font-size: 1.1rem;
}

.compact-field {
  display: inline-flex;
  align-items: center;
  gap: 0.35rem;
  font-size: 0.8rem;
  color: #b4bdce;
}

.compact-field input {
  width: 68px;
  height: 32px;
  padding: 0 0.45rem;
  border: 1px solid #2c3345;
  border-radius: 6px;
  background: #0e1118;
  color: #f2f4f8;
  font: inherit;
}

.compact-field.wide input {
  width: 220px;
}

.checkbox-field {
  display: inline-flex;
  align-items: center;
  gap: 0.3rem;
  font-size: 0.82rem;
  color: #cbd5e1;
}

.beat-readout {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 0.82rem;
  color: #5eead4;
  min-width: 78px;
}

.tracks-toolbar {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 1rem;
  gap: 1rem;
}

.tracks-toolbar h3 {
  margin: 0;
  font-size: 1rem;
}

.track-list {
  display: grid;
  gap: 0.75rem;
}

.track-row {
  display: grid;
  grid-template-columns: 230px 1fr;
  gap: 0.75rem;
  padding: 0.75rem;
  border: 1px solid #242936;
  border-radius: 8px;
  background: #10141d;
}

.track-controls {
  display: grid;
  gap: 0.5rem;
}

.track-head {
  display: flex;
  align-items: center;
  gap: 0.45rem;
}

.kind-tag {
  padding: 0.1rem 0.4rem;
  border-radius: 4px;
  font-size: 0.68rem;
  text-transform: uppercase;
  font-weight: 700;
  background: #173432;
  color: #5eead4;
}

.kind-tag[data-kind="audio"] {
  background: #172a3e;
  color: #7dd3fc;
}

.track-name {
  flex: 1;
  min-width: 0;
  padding: 0.25rem 0.45rem;
  border: 1px solid #242936;
  border-radius: 5px;
  background: #0c0f16;
  color: #f2f4f8;
  font-size: 0.85rem;
}

.mixer-row {
  display: flex;
  align-items: center;
  gap: 0.4rem;
}

.mixer-row input[type="range"] {
  flex: 1;
  min-width: 60px;
}

.mix-btn {
  width: 26px;
  height: 24px;
  border: 1px solid #303749;
  border-radius: 4px;
  background: #1a2030;
  color: #cbd5e1;
  font-size: 0.72rem;
  font-weight: 700;
  cursor: pointer;
}

.mix-btn.active {
  border-color: #f59e0b;
  background: #422b09;
  color: #fcd34d;
}

.mix-btn.solo.active {
  border-color: #2dd4bf;
  background: #0f3a36;
  color: #5eead4;
}

.gain-label {
  font-size: 0.72rem;
  color: #9ba5b8;
  min-width: 34px;
  text-align: right;
}

.track-actions {
  display: flex;
  gap: 0.4rem;
}

.btn.small {
  padding: 0.25rem 0.55rem;
  font-size: 0.75rem;
}

.lane {
  position: relative;
  min-height: 76px;
  border: 1px solid #1e2432;
  border-radius: 6px;
  background: repeating-linear-gradient(
    90deg,
    #0c0f16 0%,
    #0c0f16 24.5%,
    #181e2c 25%,
    #0c0f16 25.5%
  );
  overflow: hidden;
}

.playhead {
  position: absolute;
  top: 0;
  bottom: 0;
  width: 2px;
  background: #f8fafc;
  pointer-events: none;
  z-index: 2;
}

.clip-block {
  position: absolute;
  top: 8px;
  bottom: 8px;
  padding: 0.35rem 0.5rem;
  border: 1px solid #2dd4bf;
  border-radius: 6px;
  background: rgba(20, 184, 166, 0.22);
  color: #e2f9f5;
  text-align: left;
  cursor: pointer;
  overflow: hidden;
  display: flex;
  flex-direction: column;
  justify-content: space-between;
}

.clip-block.audio {
  border-color: #38bdf8;
  background: rgba(56, 189, 248, 0.2);
}

.clip-block.selected {
  box-shadow: 0 0 0 2px #f8fafc;
}

.clip-title {
  font-size: 0.78rem;
  font-weight: 600;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.clip-meta {
  font-size: 0.68rem;
  opacity: 0.85;
}

.editor-card {
  display: grid;
  gap: 1rem;
}

.clip-inspector {
  display: flex;
  align-items: center;
  gap: 0.85rem;
  flex-wrap: wrap;
}

.audio-editor {
  display: grid;
  gap: 0.75rem;
}

.audio-inputs {
  display: flex;
  align-items: center;
  gap: 1rem;
  flex-wrap: wrap;
}

@media (max-width: 760px) {
  .track-row {
    grid-template-columns: 1fr;
  }
}
</style>

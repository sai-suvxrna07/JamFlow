<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from "vue";

import { type AssetRecord, getAiStatus, transcribeAudioAsset, uploadAudioAsset } from "../lib/api";
import { VocalRecorder, type VocalRecorderState } from "../lib/vocalRecorder";
import { useAuthStore } from "../stores/auth";
import { useTimelineStore } from "../stores/timeline";
import AudioWaveform from "./AudioWaveform.vue";

const auth = useAuthStore();
const timeline = useTimelineStore();

const recorderState = ref<VocalRecorderState>("idle");
const countdownBeat = ref<number | null>(null);
const levelUi = ref(0);
const error = ref<string | null>(null);
const notice = ref<string | null>(null);
const lyricsDraft = ref(timeline.project?.lyrics ?? "");
const previewUrl = ref<string | null>(null);
const takeDurationS = ref(0);
const uploading = ref(false);
const transcribing = ref(false);
const transcriptionAvailable = ref(false);
const useMetronome = ref(true);
const meterCanvas = ref<HTMLCanvasElement | null>(null);

let recorder: VocalRecorder | null = null;

const bpm = computed(() => timeline.project?.bpm ?? 120);
const beatsPerBar = computed(() => timeline.beatsPerBar);
const canRecord = computed(
  () => Boolean(timeline.project) && recorderState.value !== "recording" && !uploading.value,
);
const hasTake = computed(() => Boolean(previewUrl.value));
const statusLabel = computed(() => {
  if (recorderState.value === "requesting") return "Requesting microphone…";
  if (recorderState.value === "countdown") {
    return `Get ready — ${countdownBeat.value ?? "…"}`;
  }
  if (recorderState.value === "recording") return "Recording…";
  if (recorderState.value === "stopped") return "Take ready";
  return "Idle";
});

function ensureRecorder(): VocalRecorder {
  if (recorder) return recorder;
  recorder = new VocalRecorder({
    bpm: bpm.value,
    beatsPerBar: beatsPerBar.value,
    countdownBars: 1,
    metronomeEnabled: useMetronome.value,
    onStateChange: (state) => {
      recorderState.value = state;
      if (state !== "countdown") countdownBeat.value = null;
    },
    onCountdownBeat: (remaining) => {
      countdownBeat.value = remaining;
    },
    onLevel: (peak) => {
      levelUi.value = peak;
    },
    onError: (message) => {
      error.value = message;
    },
  });
  if (meterCanvas.value) {
    recorder.attachMeterCanvas(meterCanvas.value);
  }
  return recorder;
}

watch(meterCanvas, (el) => {
  recorder?.attachMeterCanvas(el);
});

watch(
  () => timeline.project?.lyrics,
  (value) => {
    if (typeof value === "string" && value !== lyricsDraft.value) {
      lyricsDraft.value = value;
    }
  },
);

watch([bpm, beatsPerBar, useMetronome], () => {
  recorder?.updateOptions({
    bpm: bpm.value,
    beatsPerBar: beatsPerBar.value,
    metronomeEnabled: useMetronome.value,
  });
});

async function refreshTranscriptionAvailability(): Promise<void> {
  if (!auth.accessToken) {
    transcriptionAvailable.value = false;
    return;
  }
  try {
    const status = await getAiStatus(auth.accessToken);
    transcriptionAvailable.value = Boolean(status.openai_configured);
  } catch {
    transcriptionAvailable.value = false;
  }
}

async function handleEnableMic(): Promise<void> {
  error.value = null;
  notice.value = null;
  try {
    const rec = ensureRecorder();
    await rec.prepare();
    notice.value = "Microphone ready.";
  } catch (err) {
    error.value = err instanceof Error ? err.message : "Microphone failed.";
  }
}

async function handleRecord(): Promise<void> {
  error.value = null;
  notice.value = null;
  try {
    const rec = ensureRecorder();
    rec.updateOptions({
      bpm: bpm.value,
      beatsPerBar: beatsPerBar.value,
      metronomeEnabled: useMetronome.value,
      countdownBars: 1,
    });
    await rec.startWithCountdown();
  } catch (err) {
    error.value = err instanceof Error ? err.message : "Could not start recording.";
  }
}

async function handleStop(): Promise<void> {
  error.value = null;
  const take = (await recorder?.stop()) ?? null;
  if (take) {
    previewUrl.value = take.objectUrl;
    takeDurationS.value = take.durationMs / 1000;
    notice.value = `Captured ${(take.durationMs / 1000).toFixed(1)}s take.`;
  }
}

function handleReRecord(): void {
  recorder?.clearTake();
  previewUrl.value = null;
  takeDurationS.value = 0;
  notice.value = null;
  void handleRecord();
}

function handleLyricsInput(event: Event): void {
  const value = (event.target as HTMLTextAreaElement).value;
  lyricsDraft.value = value;
  timeline.updateProjectLyrics(value);
}

async function handleAddToTimeline(): Promise<void> {
  if (!auth.accessToken || !timeline.project || !recorder) return;
  const take = recorder.getTake();
  if (!take) {
    error.value = "Record a take before adding it to the timeline.";
    return;
  }
  uploading.value = true;
  error.value = null;
  notice.value = null;
  try {
    const ext = take.mimeType.includes("ogg")
      ? "ogg"
      : take.mimeType.includes("mp4")
        ? "m4a"
        : "webm";
    const file = new File([take.blob], `vocal-take.${ext}`, { type: take.mimeType });
    const asset = await uploadAudioAsset(auth.accessToken, file, timeline.project.id, {
      durationS: take.durationMs / 1000,
      source: "vocal",
    });
    timeline.addVocalTrackToTimeline(asset, {
      name: "Vocals",
      localObjectUrl: take.objectUrl,
    });
    notice.value = "Vocal take added to the timeline. Save the project to persist it.";
  } catch (err) {
    error.value = err instanceof Error ? err.message : "Failed to upload vocal take.";
  } finally {
    uploading.value = false;
  }
}

async function handleTranscribe(): Promise<void> {
  if (!auth.accessToken || !timeline.project || !recorder) return;
  const take = recorder.getTake();
  if (!take) {
    error.value = "Record a take before transcribing.";
    return;
  }
  if (!transcriptionAvailable.value) {
    error.value =
      "Auto-transcription needs OPENAI_API_KEY on the API. Paste lyrics manually for now.";
    return;
  }
  transcribing.value = true;
  error.value = null;
  notice.value = null;
  try {
    const ext = take.mimeType.includes("ogg")
      ? "ogg"
      : take.mimeType.includes("mp4")
        ? "m4a"
        : "webm";
    const file = new File([take.blob], `vocal-take.${ext}`, { type: take.mimeType });
    const asset: AssetRecord = await uploadAudioAsset(auth.accessToken, file, timeline.project.id, {
      durationS: take.durationMs / 1000,
      source: "vocal",
    });
    const result = await transcribeAudioAsset(auth.accessToken, asset.id, timeline.project.id);
    lyricsDraft.value = result.text;
    timeline.updateProjectLyrics(result.text);
    notice.value = `Transcribed with ${result.provider} (${result.latency_ms} ms).`;
  } catch (err) {
    error.value = err instanceof Error ? err.message : "Transcription failed.";
  } finally {
    transcribing.value = false;
  }
}

function handleUseInBeatPrompt(): void {
  const text = lyricsDraft.value.trim();
  if (!text) {
    error.value = "Add lyrics before sending them to the Beat Maker prompt.";
    return;
  }
  window.dispatchEvent(
    new CustomEvent("musico:use-lyrics-in-prompt", {
      detail: { lyrics: text },
    }),
  );
  notice.value = "Lyrics sent to the Beat Maker prompt (AI Studio → Beat).";
}

onMounted(() => {
  void refreshTranscriptionAvailability();
});

onUnmounted(() => {
  recorder?.dispose();
  recorder = null;
});
</script>

<template>
  <section class="card vocals-card" data-testid="vocal-recorder-panel">
    <div class="vocals-header">
      <div>
        <h3>Record Vocals &amp; Lyrics</h3>
        <p class="muted">
          Capture a mic take at {{ bpm }} BPM, preview it, then add it as an audio track. Lyrics
          save with the project and can feed AI music prompts.
        </p>
      </div>
      <span class="status-pill" :data-state="recorderState">{{ statusLabel }}</span>
    </div>

    <div class="meter-row">
      <canvas
        ref="meterCanvas"
        class="level-meter"
        data-testid="vocal-level-meter"
        aria-hidden="true"
      />
      <span class="sr-only">Input level {{ Math.round(levelUi * 100) }} percent</span>
      <label class="checkbox-field">
        <input v-model="useMetronome" type="checkbox" data-testid="vocal-metronome-toggle" />
        <span>Metronome ({{ bpm }} BPM)</span>
      </label>
    </div>

    <div class="controls-row">
      <button
        type="button"
        class="btn ghost"
        data-testid="vocal-enable-mic"
        @click="handleEnableMic"
      >
        Enable mic
      </button>
      <button
        type="button"
        class="btn primary"
        data-testid="vocal-record-btn"
        :disabled="!canRecord"
        @click="handleRecord"
      >
        {{ recorderState === "countdown" ? "Counting…" : "Record" }}
      </button>
      <button
        type="button"
        class="btn secondary"
        data-testid="vocal-stop-btn"
        :disabled="recorderState !== 'recording' && recorderState !== 'countdown'"
        @click="handleStop"
      >
        Stop
      </button>
      <button
        type="button"
        class="btn ghost"
        data-testid="vocal-rerecord-btn"
        :disabled="!hasTake || uploading"
        @click="handleReRecord"
      >
        Re-record
      </button>
      <button
        type="button"
        class="btn primary"
        data-testid="vocal-add-timeline-btn"
        :disabled="!hasTake || uploading"
        @click="handleAddToTimeline"
      >
        {{ uploading ? "Uploading…" : "Add to Timeline" }}
      </button>
    </div>

    <div v-if="hasTake" class="preview-block">
      <AudioWaveform :audio-url="previewUrl" />
      <audio
        v-if="previewUrl"
        class="preview-audio"
        controls
        :src="previewUrl"
        data-testid="vocal-preview-audio"
      />
      <p class="muted">Preview · {{ takeDurationS.toFixed(1) }}s</p>
    </div>

    <label class="lyrics-field">
      <span class="field-label">Project lyrics</span>
      <textarea
        :value="lyricsDraft"
        class="lyrics-input"
        rows="6"
        maxlength="10000"
        data-testid="project-lyrics-input"
        placeholder="Write or paste lyrics here. They save with the project."
        @input="handleLyricsInput"
      />
    </label>

    <div class="controls-row">
      <button
        type="button"
        class="btn secondary"
        data-testid="vocal-transcribe-btn"
        :disabled="!hasTake || transcribing || uploading"
        @click="handleTranscribe"
      >
        {{
          transcribing
            ? "Transcribing…"
            : transcriptionAvailable
              ? "Auto-transcribe take"
              : "Transcribe (needs OpenAI key)"
        }}
      </button>
      <button
        type="button"
        class="btn ghost"
        data-testid="vocal-use-in-prompt-btn"
        :disabled="!lyricsDraft.trim()"
        @click="handleUseInBeatPrompt"
      >
        Use lyrics in Beat prompt
      </button>
    </div>

    <p v-if="notice" class="feedback ok" data-testid="vocal-notice">{{ notice }}</p>
    <p v-if="error" class="feedback error" role="alert">{{ error }}</p>
  </section>
</template>

<style scoped>
.vocals-card {
  display: flex;
  flex-direction: column;
  gap: 0.85rem;
}

.vocals-header {
  display: flex;
  justify-content: space-between;
  gap: 1rem;
  align-items: flex-start;
  flex-wrap: wrap;
}

.vocals-header h3 {
  margin: 0 0 0.25rem;
}

.meter-row {
  display: flex;
  align-items: center;
  gap: 0.85rem;
  flex-wrap: wrap;
}

.level-meter {
  flex: 1 1 220px;
  height: 14px;
  border-radius: 4px;
  border: 1px solid #242936;
  background: #0c0f16;
  min-width: 160px;
}

.controls-row {
  display: flex;
  flex-wrap: wrap;
  gap: 0.5rem;
}

.preview-block {
  display: flex;
  flex-direction: column;
  gap: 0.5rem;
}

.preview-audio {
  width: 100%;
}

.lyrics-field {
  display: flex;
  flex-direction: column;
  gap: 0.35rem;
}

.field-label {
  font-size: 0.85rem;
  color: #94a3b8;
}

.lyrics-input {
  width: 100%;
  resize: vertical;
  min-height: 120px;
  border-radius: 8px;
  border: 1px solid #242936;
  background: #0c0f16;
  color: #e2e8f0;
  padding: 0.65rem 0.75rem;
  font: inherit;
  line-height: 1.45;
}

.status-pill {
  display: inline-flex;
  align-items: center;
  padding: 0.2rem 0.6rem;
  border-radius: 999px;
  font-size: 0.75rem;
  border: 1px solid #334155;
  color: #cbd5e1;
}

.status-pill[data-state="recording"] {
  border-color: #f87171;
  color: #fecaca;
}

.status-pill[data-state="countdown"] {
  border-color: #fbbf24;
  color: #fde68a;
}

.status-pill[data-state="stopped"] {
  border-color: #2dd4bf;
  color: #99f6e4;
}

.checkbox-field {
  display: inline-flex;
  align-items: center;
  gap: 0.4rem;
  font-size: 0.85rem;
  color: #94a3b8;
}

.feedback.ok {
  color: #5eead4;
}

.sr-only {
  position: absolute;
  width: 1px;
  height: 1px;
  padding: 0;
  margin: -1px;
  overflow: hidden;
  clip: rect(0, 0, 0, 0);
  white-space: nowrap;
  border: 0;
}
</style>

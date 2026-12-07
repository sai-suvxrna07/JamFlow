<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from "vue";

import {
  BEAT_GENRE_OPTIONS,
  BEAT_SONG_LENGTH_OPTIONS,
  MAX_AI_PROMPT_CHARS,
  type AiBeatGenre,
  type AiFillMode,
  type AiGeneratedPart,
  type AiProviderStatusItem,
  type AiProviderTestItem,
  type AiRole,
  type AiStatusResponse,
  type BeatGenerateResponse,
  type FillGenerateResponse,
  type QuotaInfo,
  type TokenUsage,
  computeBeatMotifBars,
  generateBeat,
  generateContextFill,
  getAiStatus,
  testAiProviders,
} from "../lib/api";
import {
  countGenerationEvents,
  createGenerationResultRef,
  decodeBase64AudioDeferred,
  storeGenerationResult,
} from "../lib/aiGenerationPerf";
import { useAuthStore } from "../stores/auth";
import { useDawStore } from "../stores/daw";
import { useTimelineStore } from "../stores/timeline";
import AiAssistantPanel from "./AiAssistantPanel.vue";
import StemsPanel from "./StemsPanel.vue";
import VocalRecorderPanel from "./VocalRecorderPanel.vue";

type SubTab = "beat" | "fill" | "melody" | "stems" | "vocals";

const activeSubTab = ref<SubTab>("beat");
const includeProjectLyrics = ref(true);

const auth = useAuthStore();
const timeline = useTimelineStore();
const daw = useDawStore();

const GENRES = BEAT_GENRE_OPTIONS;
const SONG_LENGTHS = BEAT_SONG_LENGTH_OPTIONS;

const ROLES: Array<{ id: AiRole; label: string }> = [
  { id: "drums", label: "Drums" },
  { id: "bass", label: "Bass" },
  { id: "chords", label: "Chords" },
  { id: "lead", label: "Lead" },
  { id: "pad", label: "Pad" },
];

// AI provider live status & on-demand key test state
const aiStatus = ref<AiStatusResponse | null>(null);
const testingProviders = ref(false);
const testResults = ref<AiProviderTestItem[] | null>(null);
const testError = ref<string | null>(null);

// Beat Maker state
const beatGenre = ref<AiBeatGenre>("trap");
const beatPrompt = ref("Drake type late night beat sounding like 4pm in Calabasas, violin solo");
const beatSongBars = ref<number>(48);
const beatAutoStyleTempoKey = ref(true);
const beatIncludeBass = ref(true);
const beatIncludeMelody = ref(true);
const beatScaleLock = ref(true);
const beatPlaceOnPlaylist = ref(true);
const beatLoading = ref(false);
const beatApplying = ref(false);
const beatApplyProgress = ref<{ done: number; total: number } | null>(null);
const beatProgress = ref<string | null>(null);
const beatError = ref<string | null>(null);
const beatResult = createGenerationResultRef<BeatGenerateResponse>();
const beatAudioUrl = ref<string | null>(null);
const beatAppliedNotice = ref<string | null>(null);
let beatAudioDecodeCancel: { cancel: () => void } | null = null;
let beatAbortController: AbortController | null = null;
let beatProgressTimer: number | null = null;

// Context Fill state
const fillMode = ref<AiFillMode>("vertical");
const fillGenre = ref<AiBeatGenre>("lofi");
const fillPrompt = ref("add tight drums and warm bass locked to my chords");
const fillBarStart = ref(0);
const fillBarEnd = ref(2);
const fillRoles = ref<AiRole[]>(["drums", "bass"]);
const fillScaleLock = ref(true);
const fillPlaceOnPlaylist = ref(true);
const fillLoading = ref(false);
const fillApplying = ref(false);
const fillError = ref<string | null>(null);
const fillResult = createGenerationResultRef<FillGenerateResponse>();
const fillAppliedNotice = ref<string | null>(null);

const latestQuota = ref<QuotaInfo | null>(null);

const projectKey = computed(() => timeline.project?.key ?? "C major");
const projectBpm = computed(() => timeline.project?.bpm ?? 120);
const projectTimeSignature = computed(() => timeline.project?.time_signature ?? "4/4");

async function refreshAiStatus(): Promise<void> {
  if (!auth.accessToken) return;
  try {
    aiStatus.value = await getAiStatus(auth.accessToken);
  } catch {
    // Non-blocking diagnostic status fetch.
  }
}

async function onTestAiKeys(): Promise<void> {
  if (!auth.accessToken || testingProviders.value) return;
  testingProviders.value = true;
  testError.value = null;
  try {
    const res = await testAiProviders(auth.accessToken, "all");
    testResults.value = res.results;
    await refreshAiStatus();
  } catch (err) {
    testError.value = err instanceof Error ? err.message : "Failed to test AI keys.";
  } finally {
    testingProviders.value = false;
  }
}

function providerDisplayName(provider: string): string {
  const head = provider.split(":")[0]?.toLowerCase() ?? provider.toLowerCase();
  if (head === "openai_beat") return "OpenAI Beat";
  if (head === "openai") return "OpenAI";
  if (head === "gemini") return "Gemini";
  if (head === "suno") return "Suno";
  if (head === "lyria") return "Lyria";
  if (head === "elevenlabs") return "ElevenLabs";
  return provider;
}

function clearBeatProgressTimer(): void {
  if (beatProgressTimer !== null) {
    window.clearInterval(beatProgressTimer);
    beatProgressTimer = null;
  }
}

function cancelBeatGeneration(): void {
  beatAbortController?.abort();
  beatAbortController = null;
  clearBeatProgressTimer();
  beatProgress.value = null;
  beatLoading.value = false;
  revokeBeatAudioUrl();
}

function formatTestModel(res: AiProviderTestItem): string {
  const requested = res.model_requested ?? null;
  const used = res.model_used ?? res.model;
  if (res.model_fallback_used && requested && used && requested !== used) {
    return `${requested} → ${used}`;
  }
  return used || res.model;
}

function revokeBeatAudioUrl(): void {
  beatAudioDecodeCancel?.cancel();
  beatAudioDecodeCancel = null;
  if (
    beatAudioUrl.value &&
    typeof URL !== "undefined" &&
    typeof URL.revokeObjectURL === "function"
  ) {
    URL.revokeObjectURL(beatAudioUrl.value);
  }
  beatAudioUrl.value = null;
}

function queueBeatAudioDecode(audioBase64: string, mimeType: string): void {
  revokeBeatAudioUrl();
  beatAudioDecodeCancel = decodeBase64AudioDeferred(audioBase64, mimeType, (url) => {
    beatAudioDecodeCancel = null;
    beatAudioUrl.value = url;
  });
}

function audioFileExtension(mimeType: string): string {
  if (mimeType.includes("wav")) return "wav";
  if (mimeType.includes("ogg")) return "ogg";
  return "mp3";
}

function formatGenerationBadge(res: {
  provider: string;
  model?: string | null;
  used_fallback?: boolean;
  usage?: TokenUsage | null;
}): string {
  if (res.used_fallback || res.provider === "rule-based-fallback" || res.provider === "mock") {
    return "Fallback · Built-in Engine";
  }
  const label = providerDisplayName(res.provider);
  const model = res.model ?? (res.provider.includes(":") ? res.provider.split(":")[1] : null);
  const parts = [label];
  if (model) parts.push(model);
  if (res.usage && res.usage.total_tokens > 0) {
    parts.push(`${res.usage.total_tokens} tokens`);
  }
  return parts.join(" · ");
}

function isFallbackResult(res: { provider: string; used_fallback?: boolean }): boolean {
  return Boolean(
    res.used_fallback || res.provider === "rule-based-fallback" || res.provider === "mock",
  );
}

function providerChipClass(item: AiProviderStatusItem): string {
  if (!item.configured) return "provider-unconfigured";
  if (item.last_ok === true) return "provider-ok";
  if (item.last_ok === false) return "provider-err";
  return "provider-ready";
}

function truncateChipError(err: string | null | undefined, max = 72): string {
  if (!err) return "Failed";
  const cleaned = err.replace(/\s+/g, " ").trim();
  if (cleaned.length <= max) return cleaned;
  return `${cleaned.slice(0, max - 1)}…`;
}

function providerChipLabel(item: AiProviderStatusItem): string {
  const name = providerDisplayName(item.provider);
  if (!item.configured) return `${name}: not set`;
  if (item.last_ok === true) {
    const ms = item.last_latency_ms !== null ? ` ${item.last_latency_ms}ms` : "";
    return `${name} · OK${ms}`;
  }
  if (item.last_ok === false) {
    return `${name} · ${truncateChipError(item.last_error)}`;
  }
  return `${name} · Set (${item.model})`;
}

function partPresetId(part: AiGeneratedPart): string | null {
  const pid = part.instrument_json?.presetId;
  return typeof pid === "string" && pid.length > 0 ? pid : null;
}

function toggleFillRole(role: AiRole): void {
  if (fillRoles.value.includes(role)) {
    if (fillRoles.value.length > 1) {
      fillRoles.value = fillRoles.value.filter((r) => r !== role);
    }
  } else {
    fillRoles.value = [...fillRoles.value, role];
  }
}

function activeStepCount(part: AiGeneratedPart): number {
  return part.steps.filter((s) => s.active).length;
}

async function onGenerateBeat(): Promise<void> {
  if (!auth.accessToken || beatLoading.value) return;
  cancelBeatGeneration();
  const controller = new AbortController();
  beatAbortController = controller;
  beatLoading.value = true;
  beatError.value = null;
  beatAppliedNotice.value = null;
  beatProgress.value = "Submitting beat job…";
  daw.stopAiPreview();

  const startedAt = Date.now();
  clearBeatProgressTimer();
  beatProgressTimer = window.setInterval(() => {
    const elapsedS = Math.floor((Date.now() - startedAt) / 1000);
    if (elapsedS < 8) {
      beatProgress.value = `Waiting for music provider… ${elapsedS}s`;
    } else if (elapsedS < 40) {
      beatProgress.value = `Polling / generating audio… ${elapsedS}s (Suno can take up to ~90s)`;
    } else {
      beatProgress.value = `Still working… ${elapsedS}s — you can Cancel anytime`;
    }
  }, 1000);

  const motifBars = computeBeatMotifBars(beatSongBars.value);
  const projectLyrics = includeProjectLyrics.value ? (timeline.project?.lyrics ?? "").trim() : "";
  const cleanedPrompt = (beatPrompt.value.trim() || `${beatGenre.value} groove`).slice(
    0,
    MAX_AI_PROMPT_CHARS,
  );
  try {
    const res = await generateBeat(
      auth.accessToken,
      {
        project_id: daw.projectId,
        prompt: cleanedPrompt,
        genre: beatGenre.value,
        key: projectKey.value,
        bpm: projectBpm.value,
        bars: motifBars,
        song_bars: beatSongBars.value,
        auto_style_tempo_key: beatAutoStyleTempoKey.value,
        time_signature: projectTimeSignature.value,
        include_bass: beatIncludeBass.value,
        include_melody: beatIncludeMelody.value,
        scale_lock: beatScaleLock.value,
        lyrics: projectLyrics || null,
        instrumental: !projectLyrics,
      },
      { signal: controller.signal },
    );
    if (controller.signal.aborted) return;
    // shallowRef + markRaw: a 48-bar response has thousands of nested notes/steps;
    // deep reactivity previously froze the tab the moment generation finished.
    storeGenerationResult(beatResult, res);
    if (res.generated_audio?.audio_base64) {
      queueBeatAudioDecode(res.generated_audio.audio_base64, res.generated_audio.mime_type);
    } else {
      revokeBeatAudioUrl();
    }
    latestQuota.value = res.quota;
    void refreshAiStatus();
  } catch (err) {
    if (controller.signal.aborted) {
      beatError.value = null;
      return;
    }
    const message = err instanceof Error ? err.message : "Beat generation failed.";
    if (/cancelled|canceled|aborted/i.test(message)) {
      beatError.value = null;
      return;
    }
    beatError.value = message;
  } finally {
    clearBeatProgressTimer();
    if (beatAbortController === controller) {
      beatAbortController = null;
    }
    beatProgress.value = null;
    beatLoading.value = false;
  }
}

async function onPreviewBeat(): Promise<void> {
  if (!beatResult.value) return;
  if (daw.isPreviewingAi) {
    daw.stopAiPreview();
    return;
  }
  await daw.previewAiParts({
    patternName: beatResult.value.pattern_name,
    stepCount: beatResult.value.step_count,
    lengthBeats: beatResult.value.length_beats,
    swing: beatResult.value.swing,
    parts: beatResult.value.parts,
    bpm: beatAutoStyleTempoKey.value ? beatResult.value.suggested_bpm : undefined,
    withContext: false,
  });
}

async function onApplyBeat(): Promise<void> {
  if (!beatResult.value || beatApplying.value) return;
  beatApplying.value = true;
  beatAppliedNotice.value = null;
  beatApplyProgress.value = {
    done: 0,
    total: Math.max(1, beatResult.value.arrangement_sections?.length ?? 1),
  };
  const sections = beatResult.value.arrangement_sections ?? [];
  const stats = countGenerationEvents(beatResult.value.parts, sections);
  try {
    const applied = await daw.applyGeneratedPartsToDaw({
      patternName: beatResult.value.pattern_name,
      stepCount: beatResult.value.step_count,
      lengthBeats: beatResult.value.length_beats,
      swing: beatResult.value.swing,
      parts: beatResult.value.parts,
      arrangementSections: sections,
      suggestedBpm: beatResult.value.suggested_bpm,
      suggestedKey: beatResult.value.suggested_key,
      applyTempoKey: beatAutoStyleTempoKey.value,
      targetMode: "new_pattern",
      placeOnPlaylist: beatPlaceOnPlaylist.value,
      barStart: 0,
      reuseExistingChannels: false,
      chunked: true,
      onProgress: (done, total) => {
        beatApplyProgress.value = { done, total };
      },
    });
    if (applied) {
      const arrangementLabel =
        applied.patternIds.length > 1
          ? ` across ${applied.patternIds.length} song sections (${beatResult.value.total_bars ?? beatSongBars.value} bars on Playlist)`
          : ` to "${beatResult.value.pattern_name}"`;
      beatAppliedNotice.value = `Applied ${applied.channelIds.length} editable channels${arrangementLabel} (${stats.notes} notes). Press Ctrl/Cmd+Z to undo.`;
    }
  } finally {
    beatApplying.value = false;
    beatApplyProgress.value = null;
  }
}

function onDiscardBeat(): void {
  daw.stopAiPreview();
  revokeBeatAudioUrl();
  beatResult.value = null;
  beatAppliedNotice.value = null;
}

async function onGenerateFill(): Promise<void> {
  if (!auth.accessToken) return;
  fillLoading.value = true;
  fillError.value = null;
  fillAppliedNotice.value = null;
  daw.stopAiPreview();

  const start = Math.max(0, Math.floor(fillBarStart.value));
  const end = Math.max(start + 1, Math.min(start + 4, Math.floor(fillBarEnd.value)));
  fillBarStart.value = start;
  fillBarEnd.value = end;

  const cleanedFillPrompt = (fillPrompt.value.trim() || `fill ${fillRoles.value.join(", ")}`).slice(
    0,
    MAX_AI_PROMPT_CHARS,
  );
  try {
    const snapshot = daw.serializeContextSnapshot();
    const res = await generateContextFill(auth.accessToken, {
      project_id: daw.projectId,
      prompt: cleanedFillPrompt,
      genre: fillGenre.value,
      key: projectKey.value,
      bpm: projectBpm.value,
      time_signature: projectTimeSignature.value,
      fill_mode: fillMode.value,
      bar_start: start,
      bar_end: end,
      target_roles: fillRoles.value,
      scale_lock: fillScaleLock.value,
      channels: snapshot.channels,
      patterns: snapshot.patterns,
      playlist_lanes: snapshot.playlist_lanes,
    });
    storeGenerationResult(fillResult, res);
    latestQuota.value = res.quota;
    void refreshAiStatus();
  } catch (err) {
    fillError.value = err instanceof Error ? err.message : "Context fill failed.";
  } finally {
    fillLoading.value = false;
  }
}

async function onPreviewFillInContext(): Promise<void> {
  if (!fillResult.value) return;
  if (daw.isPreviewingAi) {
    daw.stopAiPreview();
    return;
  }
  await daw.previewAiParts({
    patternName: fillResult.value.pattern_name,
    stepCount: fillResult.value.step_count,
    lengthBeats: fillResult.value.length_beats,
    swing: fillResult.value.swing,
    parts: fillResult.value.parts,
    withContext: true,
  });
}

async function onAcceptFill(): Promise<void> {
  if (!fillResult.value || fillApplying.value) return;
  fillApplying.value = true;
  try {
    const applied = await daw.applyGeneratedPartsToDaw({
      patternName: fillResult.value.pattern_name,
      stepCount: fillResult.value.step_count,
      lengthBeats: fillResult.value.length_beats,
      swing: fillResult.value.swing,
      parts: fillResult.value.parts,
      targetMode: fillResult.value.fill_mode === "vertical" ? "active_pattern" : "new_pattern",
      placeOnPlaylist: fillPlaceOnPlaylist.value,
      barStart: fillResult.value.bar_start,
      reuseExistingChannels: false,
      chunked: false,
    });
    if (applied) {
      fillAppliedNotice.value = `Accepted ${applied.channelIds.length} editable channels (bars ${fillResult.value.bar_start + 1}–${fillResult.value.bar_end}).`;
    }
  } finally {
    fillApplying.value = false;
  }
}

function onDiscardFill(): void {
  daw.stopAiPreview();
  fillResult.value = null;
  fillAppliedNotice.value = null;
}

function onUseLyricsInPrompt(event: Event): void {
  const detail = (event as CustomEvent<{ lyrics?: string }>).detail;
  const lyrics = detail?.lyrics?.trim();
  if (!lyrics) return;
  activeSubTab.value = "beat";
  const marker = "\n\nCustom lyrics:\n";
  const withoutOld = beatPrompt.value.includes(marker)
    ? beatPrompt.value.slice(0, beatPrompt.value.indexOf(marker)).trimEnd()
    : beatPrompt.value.trimEnd();
  beatPrompt.value = `${withoutOld}${marker}${lyrics}`.slice(0, MAX_AI_PROMPT_CHARS);
  includeProjectLyrics.value = true;
}

onMounted(() => {
  void refreshAiStatus();
  window.addEventListener("musico:use-lyrics-in-prompt", onUseLyricsInPrompt);
});

onUnmounted(() => {
  window.removeEventListener("musico:use-lyrics-in-prompt", onUseLyricsInPrompt);
  cancelBeatGeneration();
  daw.stopAiPreview();
  revokeBeatAudioUrl();
});
</script>

<template>
  <section class="ai-studio" data-testid="ai-studio-tab">
    <header class="ai-studio-header">
      <div class="subtab-bar" role="tablist" aria-label="AI Studio tools">
        <button
          type="button"
          role="tab"
          class="subtab-btn"
          :class="{ active: activeSubTab === 'beat' }"
          :aria-selected="activeSubTab === 'beat'"
          data-testid="ai-subtab-beat"
          @click="activeSubTab = 'beat'"
        >
          Beat Maker
        </button>
        <button
          type="button"
          role="tab"
          class="subtab-btn"
          :class="{ active: activeSubTab === 'fill' }"
          :aria-selected="activeSubTab === 'fill'"
          data-testid="ai-subtab-fill"
          @click="activeSubTab = 'fill'"
        >
          Context Fill
        </button>
        <button
          type="button"
          role="tab"
          class="subtab-btn"
          :class="{ active: activeSubTab === 'melody' }"
          :aria-selected="activeSubTab === 'melody'"
          data-testid="ai-subtab-melody"
          @click="activeSubTab = 'melody'"
        >
          Melody &amp; Chords
        </button>
        <button
          type="button"
          role="tab"
          class="subtab-btn"
          :class="{ active: activeSubTab === 'stems' }"
          :aria-selected="activeSubTab === 'stems'"
          data-testid="ai-subtab-stems"
          @click="activeSubTab = 'stems'"
        >
          Stems
        </button>
        <button
          type="button"
          role="tab"
          class="subtab-btn"
          :class="{ active: activeSubTab === 'vocals' }"
          :aria-selected="activeSubTab === 'vocals'"
          data-testid="ai-subtab-vocals"
          @click="activeSubTab = 'vocals'"
        >
          Vocals
        </button>
      </div>
      <div class="studio-meta">
        <span class="meta-pill">{{ projectKey }}</span>
        <span class="meta-pill">{{ projectBpm }} BPM</span>
        <span v-if="latestQuota" class="meta-pill quota-pill" data-testid="ai-quota-pill">
          Quota {{ latestQuota.used }}/{{ latestQuota.limit }}
        </span>
      </div>
    </header>

    <!-- COMPACT AI PROVIDER STATUS BAR -->
    <div v-if="aiStatus" class="provider-bar" data-testid="ai-provider-bar">
      <div class="provider-chips">
        <span class="provider-mode-label">AI ({{ aiStatus.llm_provider }})</span>
        <span
          v-for="item in aiStatus.providers"
          :key="item.provider"
          class="provider-chip"
          :class="providerChipClass(item)"
          :title="item.last_error ?? item.model"
          :data-testid="`ai-provider-chip-${item.provider}`"
        >
          <span class="status-dot"></span>
          {{ providerChipLabel(item) }}
        </span>
      </div>
      <button
        type="button"
        class="test-keys-btn"
        :disabled="testingProviders"
        data-testid="ai-test-keys-btn"
        @click="onTestAiKeys"
      >
        {{ testingProviders ? "Testing..." : "Test AI Keys" }}
      </button>
    </div>
    <div
      v-if="aiStatus?.last_beat_error"
      class="provider-test-banner provider-test-err"
      role="status"
      data-testid="ai-last-beat-error"
    >
      Last beat
      <template v-if="aiStatus.last_beat_model_requested || aiStatus.last_beat_model">
        ({{ aiStatus.last_beat_model_requested || aiStatus.last_beat_model
        }}<template
          v-if="
            aiStatus.last_beat_model &&
            aiStatus.last_beat_model_requested &&
            aiStatus.last_beat_model !== aiStatus.last_beat_model_requested
          "
        >
          → {{ aiStatus.last_beat_model }}</template
        >)
      </template>
      :
      {{ aiStatus.last_beat_error }}
    </div>

    <div v-if="testError" class="provider-test-banner provider-test-err" role="alert">
      {{ testError }}
    </div>
    <div v-else-if="testResults" class="provider-test-results" data-testid="ai-test-results">
      <div
        v-for="res in testResults"
        :key="res.provider"
        class="test-result-row"
        :class="res.ok ? 'test-pass' : res.configured ? 'test-fail' : 'test-unset'"
        :data-testid="`ai-test-result-${res.provider}`"
      >
        <strong>{{ providerDisplayName(res.provider) }}</strong>
        <span class="test-model">{{ formatTestModel(res) }}</span>
        <span v-if="res.ok" class="test-status">PASS · {{ res.latency_ms }}ms</span>
        <span v-else-if="!res.configured" class="test-status">Not configured</span>
        <span v-else class="test-status">FAIL · {{ res.latency_ms }}ms</span>
        <span
          v-if="res.ok && res.provider === 'suno' && res.error"
          class="test-diag"
          data-testid="ai-test-suno-credits"
        >
          {{ res.error }}
        </span>
        <span
          v-if="res.provider === 'openai' && res.key_length != null"
          class="test-diag"
          data-testid="ai-test-key-shape"
        >
          key {{ res.key_prefix ?? "?" }}… len={{ res.key_length
          }}{{ res.key_chars_removed ? ` · cleaned ${res.key_chars_removed} chars` : ""
          }}{{ res.key_well_formed === false ? " · malformed shape" : "" }}
        </span>
        <span
          v-if="res.http_status != null || res.error_type || res.error_code"
          class="test-diag"
          data-testid="ai-test-http"
        >
          <template v-if="res.http_status != null">HTTP {{ res.http_status }}</template>
          <template v-if="res.error_type"> · {{ res.error_type }}</template>
          <template v-if="res.error_code"> / {{ res.error_code }}</template>
        </span>
        <span v-if="res.timeout_stage" class="test-diag test-timeout" data-testid="ai-test-timeout">
          timed out after {{ res.timeout_budget_s ?? "?" }}s at stage {{ res.timeout_stage }}
        </span>
        <span v-if="res.failure_kind" class="test-diag">kind={{ res.failure_kind }}</span>
        <span v-if="res.error_message" class="test-diag">{{ res.error_message }}</span>
        <span v-else-if="res.error" class="test-diag">{{ res.error }}</span>
        <span v-if="res.hint" class="test-hint">{{ res.hint }}</span>
      </div>
    </div>

    <!-- BEAT MAKER -->
    <div v-if="activeSubTab === 'beat'" class="studio-body" data-testid="beat-maker-panel">
      <div class="control-block">
        <span class="field-label">Genre</span>
        <div class="chip-row">
          <button
            v-for="g in GENRES"
            :key="g.id"
            type="button"
            class="chip-btn"
            :class="{ active: beatGenre === g.id }"
            :data-testid="`beat-genre-${g.id}`"
            @click="beatGenre = g.id"
          >
            {{ g.label }}
          </button>
        </div>
      </div>

      <label class="control-block">
        <span class="field-label-row">
          <span class="field-label">Beat Prompt</span>
          <span class="char-counter" data-testid="beat-prompt-counter">
            {{ beatPrompt.length }} / {{ MAX_AI_PROMPT_CHARS }}
          </span>
        </span>
        <textarea
          v-model="beatPrompt"
          rows="2"
          :maxlength="MAX_AI_PROMPT_CHARS"
          class="prompt-input"
          data-testid="beat-prompt-input"
          placeholder="Describe the vibe, groove, drums, bass, and lead..."
        />
      </label>

      <div class="inline-controls">
        <label class="mini-field">
          <span>Song Length</span>
          <select v-model.number="beatSongBars" class="select-input" data-testid="beat-bars-select">
            <option v-for="opt in SONG_LENGTHS" :key="opt.value" :value="opt.value">
              {{ opt.label }}
            </option>
          </select>
        </label>
        <label class="check-field">
          <input v-model="beatAutoStyleTempoKey" type="checkbox" />
          <span>Match Style BPM &amp; Key</span>
        </label>
        <label class="check-field">
          <input v-model="beatIncludeBass" type="checkbox" />
          <span>808 / Bass</span>
        </label>
        <label class="check-field">
          <input v-model="beatIncludeMelody" type="checkbox" />
          <span>Chords &amp; Melody</span>
        </label>
        <label class="check-field">
          <input v-model="beatScaleLock" type="checkbox" />
          <span>Scale Lock</span>
        </label>
        <label class="check-field">
          <input v-model="beatPlaceOnPlaylist" type="checkbox" />
          <span>Place on Playlist</span>
        </label>
        <label class="check-field">
          <input v-model="includeProjectLyrics" type="checkbox" data-testid="beat-include-lyrics" />
          <span>Include project lyrics in audio prompt</span>
        </label>
      </div>

      <div class="action-row">
        <button
          type="button"
          class="primary-btn"
          :disabled="beatLoading"
          data-testid="beat-generate-btn"
          @click="onGenerateBeat"
        >
          {{ beatLoading ? "Generating..." : "Generate Beat" }}
        </button>
        <button
          v-if="beatLoading"
          type="button"
          class="ghost-btn"
          data-testid="beat-cancel-btn"
          @click="cancelBeatGeneration"
        >
          Cancel
        </button>
      </div>

      <p v-if="beatProgress" class="progress-banner" data-testid="beat-progress" aria-live="polite">
        {{ beatProgress }}
      </p>
      <p v-if="beatError" class="error-banner" role="alert">{{ beatError }}</p>
      <p v-if="beatAppliedNotice" class="success-banner" data-testid="beat-applied-notice">
        {{ beatAppliedNotice }}
      </p>

      <div v-if="beatResult" class="preview-card" data-testid="beat-preview-card">
        <div class="preview-head">
          <div class="preview-title-col">
            <div class="preview-title-row">
              <strong>{{ beatResult.pattern_name }}</strong>
              <span
                class="gen-badge"
                :class="isFallbackResult(beatResult) ? 'badge-fallback' : 'badge-live'"
                data-testid="beat-provider-badge"
              >
                {{ formatGenerationBadge(beatResult) }}
              </span>
            </div>
            <span class="sub-meta">
              {{ beatResult.total_bars ?? beatSongBars }} bars
              <template v-if="beatResult.suggested_bpm">
                · {{ beatResult.suggested_bpm }} BPM</template
              >
              <template v-if="beatResult.suggested_key"> · {{ beatResult.suggested_key }}</template>
              · {{ beatResult.parts.length }} channels · {{ beatResult.latency_ms }}ms
            </span>
            <span
              v-if="beatResult.fallback_reason"
              class="fallback-reason"
              data-testid="beat-fallback-reason"
            >
              {{ isFallbackResult(beatResult) ? "Fallback reason" : "Failover reason" }}:
              {{ beatResult.fallback_reason }}
            </span>
          </div>
          <div class="preview-actions">
            <button
              type="button"
              class="ghost-btn"
              data-testid="beat-preview-btn"
              @click="onPreviewBeat"
            >
              {{ daw.isPreviewingAi ? "Stop Preview" : "Preview" }}
            </button>
            <button
              type="button"
              class="accent-btn"
              data-testid="beat-apply-btn"
              :disabled="beatApplying"
              @click="onApplyBeat"
            >
              {{
                beatApplying
                  ? beatApplyProgress
                    ? `Applying ${beatApplyProgress.done}/${beatApplyProgress.total}…`
                    : "Applying…"
                  : "Apply to DAW"
              }}
            </button>
            <button
              type="button"
              class="ghost-btn"
              :disabled="beatApplying"
              @click="onGenerateBeat"
            >
              Regenerate
            </button>
            <button
              type="button"
              class="ghost-btn danger-text"
              :disabled="beatApplying"
              @click="onDiscardBeat"
            >
              Discard
            </button>
          </div>
        </div>
        <p
          v-if="beatApplying"
          class="apply-progress"
          data-testid="beat-apply-progress"
          role="status"
          aria-live="polite"
        >
          Placing song sections into the DAW — UI stays interactive while this finishes.
        </p>
        <div
          v-if="beatResult.generated_audio && beatAudioUrl"
          class="generated-audio-card"
          data-testid="beat-generated-audio"
        >
          <div class="generated-audio-head">
            <span class="generated-audio-meta">
              {{ providerDisplayName(beatResult.generated_audio.provider) }} ·
              {{ beatResult.generated_audio.model }} ·
              {{ (beatResult.generated_audio.sample_rate_hz / 1000).toFixed(1) }} kHz
              {{ beatResult.generated_audio.channels === 2 ? "Stereo" : "Mono" }} ·
              {{ Math.round(beatResult.generated_audio.duration_s) }}s
            </span>
            <a
              class="ghost-btn audio-download-link"
              :href="beatAudioUrl"
              :download="`${beatResult.pattern_name.toLowerCase().replace(/[^a-z0-9]+/g, '-')}.${audioFileExtension(beatResult.generated_audio.mime_type)}`"
              data-testid="beat-audio-download"
            >
              Download Audio
            </a>
          </div>
          <audio
            controls
            :src="beatAudioUrl"
            class="generated-audio-player"
            data-testid="beat-audio-player"
          />
          <p
            v-if="beatResult.generated_audio.structure_notes"
            class="generated-audio-notes"
            data-testid="beat-audio-notes"
          >
            {{ beatResult.generated_audio.structure_notes }}
          </p>
        </div>
        <div
          v-if="beatResult.arrangement_sections && beatResult.arrangement_sections.length > 1"
          class="arrangement-strip"
          data-testid="beat-arrangement-strip"
        >
          <span
            v-for="(sec, sIdx) in beatResult.arrangement_sections"
            :key="`${sec.name}-${sIdx}`"
            class="arrangement-chip"
            :class="`sec-${sec.section_kind}`"
            :title="`Bars ${sec.bar_start + 1}–${sec.bar_start + sec.bars} · Layers: ${sec.active_roles.join(', ')}`"
          >
            {{ sec.name }} <em>{{ sec.bars }}b</em>
          </span>
        </div>
        <ul class="parts-list">
          <li v-for="(part, idx) in beatResult.parts" :key="`${part.name}-${idx}`" class="part-row">
            <span class="part-dot" :style="{ backgroundColor: part.color }"></span>
            <span class="part-name">{{ part.name }}</span>
            <span class="part-tag">{{ part.role }}</span>
            <span v-if="partPresetId(part)" class="part-tag preset-tag">{{
              partPresetId(part)
            }}</span>
            <span v-else class="part-tag">{{ part.kind }}</span>
            <span class="part-stat">
              <template v-if="part.notes.length > 0">{{ part.notes.length }} MIDI notes</template>
              <template v-else>{{ activeStepCount(part) }} steps</template>
            </span>
            <span class="part-insert">INS {{ part.mixer_insert_index }}</span>
          </li>
        </ul>
      </div>
    </div>

    <!-- CONTEXT FILL -->
    <div v-else-if="activeSubTab === 'fill'" class="studio-body" data-testid="context-fill-panel">
      <div class="mode-switch">
        <button
          type="button"
          class="mode-btn"
          :class="{ active: fillMode === 'vertical' }"
          data-testid="fill-mode-vertical"
          @click="fillMode = 'vertical'"
        >
          <strong>Vertical Fill</strong>
          <span>Add missing parts under existing bars</span>
        </button>
        <button
          type="button"
          class="mode-btn"
          :class="{ active: fillMode === 'horizontal' }"
          data-testid="fill-mode-horizontal"
          @click="fillMode = 'horizontal'"
        >
          <strong>Horizontal Fill</strong>
          <span>Extend arrangement into next bars</span>
        </button>
      </div>

      <div class="inline-controls">
        <label class="mini-field">
          <span>Genre</span>
          <select v-model="fillGenre" class="select-input" data-testid="fill-genre-select">
            <option v-for="g in GENRES" :key="g.id" :value="g.id">{{ g.label }}</option>
          </select>
        </label>
        <label class="mini-field">
          <span>From Bar</span>
          <input
            v-model.number="fillBarStart"
            type="number"
            min="0"
            max="124"
            class="num-input"
            data-testid="fill-bar-start"
          />
        </label>
        <label class="mini-field">
          <span>To Bar</span>
          <input
            v-model.number="fillBarEnd"
            type="number"
            min="1"
            max="128"
            class="num-input"
            data-testid="fill-bar-end"
          />
        </label>
        <label class="check-field">
          <input v-model="fillScaleLock" type="checkbox" />
          <span>Scale Lock</span>
        </label>
        <label class="check-field">
          <input v-model="fillPlaceOnPlaylist" type="checkbox" />
          <span>Place on Playlist</span>
        </label>
      </div>

      <div class="control-block">
        <span class="field-label">Instruments to Fill</span>
        <div class="chip-row">
          <button
            v-for="r in ROLES"
            :key="r.id"
            type="button"
            class="chip-btn"
            :class="{ active: fillRoles.includes(r.id) }"
            :data-testid="`fill-role-${r.id}`"
            @click="toggleFillRole(r.id)"
          >
            {{ r.label }}
          </button>
        </div>
      </div>

      <label class="control-block">
        <span class="field-label-row">
          <span class="field-label">Direction / Prompt</span>
          <span class="char-counter" data-testid="fill-prompt-counter">
            {{ fillPrompt.length }} / {{ MAX_AI_PROMPT_CHARS }}
          </span>
        </span>
        <textarea
          v-model="fillPrompt"
          rows="2"
          :maxlength="MAX_AI_PROMPT_CHARS"
          class="prompt-input"
          data-testid="fill-prompt-input"
          placeholder="e.g., Add syncopated drums and warm sub-bass that follow my piano chords..."
        />
      </label>

      <div class="action-row">
        <button
          type="button"
          class="primary-btn"
          :disabled="fillLoading"
          data-testid="fill-generate-btn"
          @click="onGenerateFill"
        >
          {{ fillLoading ? "Analyzing & Generating..." : "Generate Context Fill" }}
        </button>
      </div>

      <p v-if="fillError" class="error-banner" role="alert">{{ fillError }}</p>
      <p v-if="fillAppliedNotice" class="success-banner" data-testid="fill-applied-notice">
        {{ fillAppliedNotice }}
      </p>

      <div v-if="fillResult" class="preview-card" data-testid="fill-preview-card">
        <div class="context-summary" data-testid="fill-context-summary">
          <div class="context-badges">
            <span class="ctx-pill">Key: {{ fillResult.context.key }}</span>
            <span class="ctx-pill">Density: {{ fillResult.context.rhythmic_density }}</span>
            <span class="ctx-pill">
              Existing:
              {{
                fillResult.context.existing_roles.length
                  ? fillResult.context.existing_roles.join(", ")
                  : "none"
              }}
            </span>
          </div>
          <div v-if="fillResult.context.bar_chords.length" class="chord-strip">
            <span v-for="bc in fillResult.context.bar_chords" :key="bc.bar" class="chord-chip">
              Bar {{ bc.bar + 1 }}: <strong>{{ bc.symbol }}</strong>
            </span>
          </div>
        </div>

        <div class="preview-head">
          <div class="preview-title-col">
            <div class="preview-title-row">
              <strong>{{ fillResult.pattern_name }}</strong>
              <span
                class="gen-badge"
                :class="isFallbackResult(fillResult) ? 'badge-fallback' : 'badge-live'"
                data-testid="fill-provider-badge"
              >
                {{ formatGenerationBadge(fillResult) }}
              </span>
            </div>
            <span class="sub-meta">
              {{ fillResult.fill_mode }} · bars {{ fillResult.bar_start + 1 }}–{{
                fillResult.bar_end
              }}
              · {{ fillResult.parts.length }} channels · {{ fillResult.latency_ms }}ms
            </span>
            <span
              v-if="fillResult.fallback_reason"
              class="fallback-reason"
              data-testid="fill-fallback-reason"
            >
              {{ isFallbackResult(fillResult) ? "Fallback reason" : "Failover reason" }}:
              {{ fillResult.fallback_reason }}
            </span>
          </div>
          <div class="preview-actions">
            <button
              type="button"
              class="ghost-btn"
              data-testid="fill-preview-btn"
              @click="onPreviewFillInContext"
            >
              {{ daw.isPreviewingAi ? "Stop Preview" : "Preview in Context" }}
            </button>
            <button
              type="button"
              class="accent-btn"
              data-testid="fill-accept-btn"
              :disabled="fillApplying"
              @click="onAcceptFill"
            >
              {{ fillApplying ? "Applying…" : "Accept & Apply" }}
            </button>
            <button
              type="button"
              class="ghost-btn"
              :disabled="fillApplying"
              @click="onGenerateFill"
            >
              Regenerate
            </button>
            <button
              type="button"
              class="ghost-btn danger-text"
              :disabled="fillApplying"
              @click="onDiscardFill"
            >
              Discard
            </button>
          </div>
        </div>

        <ul class="parts-list">
          <li v-for="(part, idx) in fillResult.parts" :key="`${part.name}-${idx}`" class="part-row">
            <span class="part-dot" :style="{ backgroundColor: part.color }"></span>
            <span class="part-name">{{ part.name }}</span>
            <span class="part-tag">{{ part.role }}</span>
            <span v-if="partPresetId(part)" class="part-tag preset-tag">{{
              partPresetId(part)
            }}</span>
            <span v-else class="part-tag">{{ part.kind }}</span>
            <span class="part-stat">
              <template v-if="part.notes.length > 0">{{ part.notes.length }} MIDI notes</template>
              <template v-else>{{ activeStepCount(part) }} steps</template>
            </span>
            <span class="part-insert">INS {{ part.mixer_insert_index }}</span>
          </li>
        </ul>
      </div>
    </div>

    <!-- MELODY & CHORDS -->
    <div v-else-if="activeSubTab === 'melody'" class="studio-body">
      <AiAssistantPanel />
    </div>

    <!-- STEMS -->
    <div v-else-if="activeSubTab === 'stems'" class="studio-body">
      <StemsPanel />
    </div>

    <!-- VOCALS -->
    <div v-else class="studio-body" data-testid="vocals-panel">
      <VocalRecorderPanel />
    </div>
  </section>
</template>

<style scoped>
.ai-studio {
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 0;
  background: var(--daw-surface, #161b22);
  color: var(--daw-text, #f0f4f8);
}

.ai-studio-header {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 0.5rem;
  padding: 0.45rem 0.65rem;
  border-bottom: 1px solid var(--daw-border, #262d3a);
  background: #12171f;
}

.provider-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 0.45rem;
  padding: 0.32rem 0.65rem;
  border-bottom: 1px solid var(--daw-border, #262d3a);
  background: #0e131b;
  font-size: 0.72rem;
}

.provider-chips {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.35rem;
}

.provider-mode-label {
  color: var(--daw-text-muted, #94a3b8);
  font-weight: 600;
  text-transform: uppercase;
  font-size: 0.66rem;
  letter-spacing: 0.04em;
}

.provider-chip {
  display: inline-flex;
  align-items: center;
  gap: 0.3rem;
  padding: 0.12rem 0.45rem;
  border-radius: 999px;
  border: 1px solid var(--daw-border, #262d3a);
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 0.69rem;
}

.status-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: currentColor;
}

.provider-ok {
  color: #4ade80;
  border-color: rgba(74, 222, 128, 0.35);
  background: rgba(34, 197, 94, 0.1);
}

.provider-err {
  color: #fca5a5;
  border-color: rgba(239, 68, 68, 0.4);
  background: rgba(239, 68, 68, 0.12);
}

.provider-ready {
  color: #93c5fd;
  border-color: rgba(59, 130, 246, 0.35);
  background: rgba(59, 130, 246, 0.1);
}

.provider-unconfigured {
  color: #64748b;
  background: #12171f;
}

.test-keys-btn {
  padding: 0.18rem 0.55rem;
  border-radius: 4px;
  border: 1px solid var(--daw-border, #262d3a);
  background: #1b2230;
  color: var(--daw-text, #f0f4f8);
  font-size: 0.7rem;
  font-weight: 600;
  cursor: pointer;
}

.test-keys-btn:hover:not(:disabled) {
  border-color: #2dd4bf;
  color: #ccfbf1;
}

.test-keys-btn:disabled {
  opacity: 0.6;
  cursor: progress;
}

.provider-test-results {
  display: flex;
  flex-wrap: wrap;
  gap: 0.4rem;
  padding: 0.32rem 0.65rem;
  border-bottom: 1px solid var(--daw-border, #262d3a);
  background: #0b0f16;
  font-size: 0.72rem;
}

.test-result-row {
  display: inline-flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.35rem;
  padding: 0.15rem 0.5rem;
  border-radius: 5px;
  border: 1px solid var(--daw-border, #262d3a);
  max-width: 100%;
}

.test-pass {
  border-color: rgba(74, 222, 128, 0.4);
  background: rgba(34, 197, 94, 0.12);
  color: #bbf7d0;
}

.test-fail {
  border-color: rgba(239, 68, 68, 0.45);
  background: rgba(239, 68, 68, 0.12);
  color: #fecaca;
}

.test-unset {
  color: #94a3b8;
  background: #12171f;
}

.test-model {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  opacity: 0.8;
  font-size: 0.68rem;
}

.test-status {
  font-weight: 600;
}

.test-diag {
  opacity: 0.9;
  font-size: 0.68rem;
  line-height: 1.35;
}

.test-timeout {
  color: #fdba74;
  font-weight: 600;
}

.test-hint {
  opacity: 0.75;
  font-size: 0.66rem;
  line-height: 1.35;
  width: 100%;
}

.provider-test-banner {
  padding: 0.3rem 0.65rem;
  font-size: 0.72rem;
  border-bottom: 1px solid rgba(239, 68, 68, 0.4);
  background: rgba(239, 68, 68, 0.12);
  color: #fecaca;
}

.subtab-bar {
  display: flex;
  flex-wrap: wrap;
  gap: 0.25rem;
}

.subtab-btn {
  padding: 0.3rem 0.65rem;
  border: 1px solid transparent;
  border-radius: 5px;
  background: transparent;
  color: var(--daw-text-muted, #94a3b8);
  font-size: 0.78rem;
  font-weight: 600;
  cursor: pointer;
}

.subtab-btn:hover {
  color: var(--daw-text, #f0f4f8);
  background: #1d2431;
}

.subtab-btn.active {
  background: rgba(255, 122, 47, 0.16);
  border-color: rgba(255, 122, 47, 0.45);
  color: #ffb178;
}

.studio-meta {
  display: flex;
  align-items: center;
  gap: 0.35rem;
}

.meta-pill {
  padding: 0.15rem 0.45rem;
  border-radius: 4px;
  border: 1px solid var(--daw-border, #262d3a);
  background: #0e1117;
  font-size: 0.72rem;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  color: var(--daw-text-muted, #94a3b8);
}

.quota-pill {
  color: #2dd4bf;
  border-color: rgba(45, 212, 191, 0.35);
}

.studio-body {
  flex: 1;
  min-height: 0;
  overflow: auto;
  padding: 0.7rem;
  display: flex;
  flex-direction: column;
  gap: 0.65rem;
}

.control-block {
  display: flex;
  flex-direction: column;
  gap: 0.3rem;
}

.field-label-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.5rem;
}

.field-label {
  font-size: 0.72rem;
  text-transform: uppercase;
  letter-spacing: 0.05em;
  color: var(--daw-text-muted, #94a3b8);
  font-weight: 600;
}

.char-counter {
  font-size: 0.68rem;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  color: var(--daw-text-muted, #94a3b8);
}

.chip-row {
  display: flex;
  flex-wrap: wrap;
  gap: 0.3rem;
}

.chip-btn {
  padding: 0.25rem 0.6rem;
  border-radius: 999px;
  border: 1px solid var(--daw-border, #262d3a);
  background: #0e1117;
  color: var(--daw-text-muted, #94a3b8);
  font-size: 0.76rem;
  font-weight: 600;
  cursor: pointer;
}

.chip-btn.active {
  background: rgba(45, 212, 191, 0.16);
  border-color: #2dd4bf;
  color: #ccfbf1;
}

.prompt-input {
  width: 100%;
  resize: vertical;
  border-radius: 6px;
  border: 1px solid var(--daw-border, #262d3a);
  background: #0e1117;
  color: var(--daw-text, #f0f4f8);
  padding: 0.5rem 0.6rem;
  font-size: 0.82rem;
  font-family: inherit;
}

.inline-controls {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.65rem;
}

.mini-field {
  display: flex;
  align-items: center;
  gap: 0.35rem;
  font-size: 0.76rem;
  color: var(--daw-text-muted, #94a3b8);
}

.select-input,
.num-input {
  border-radius: 5px;
  border: 1px solid var(--daw-border, #262d3a);
  background: #0e1117;
  color: var(--daw-text, #f0f4f8);
  padding: 0.25rem 0.45rem;
  font-size: 0.78rem;
}

.num-input {
  width: 4.2rem;
}

.check-field {
  display: inline-flex;
  align-items: center;
  gap: 0.3rem;
  font-size: 0.78rem;
  color: var(--daw-text, #f0f4f8);
  cursor: pointer;
}

.mode-switch {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 0.45rem;
}

.mode-btn {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 0.15rem;
  padding: 0.5rem 0.65rem;
  border-radius: 6px;
  border: 1px solid var(--daw-border, #262d3a);
  background: #0e1117;
  color: var(--daw-text-muted, #94a3b8);
  text-align: left;
  cursor: pointer;
}

.mode-btn strong {
  font-size: 0.8rem;
  color: var(--daw-text, #f0f4f8);
}

.mode-btn span {
  font-size: 0.72rem;
}

.mode-btn.active {
  border-color: #ff7a2f;
  background: rgba(255, 122, 47, 0.12);
}

.action-row {
  display: flex;
  gap: 0.5rem;
}

.primary-btn {
  padding: 0.45rem 0.9rem;
  border-radius: 6px;
  border: 1px solid #ff7a2f;
  background: #ff7a2f;
  color: #0e1117;
  font-size: 0.8rem;
  font-weight: 700;
  cursor: pointer;
}

.primary-btn:disabled {
  opacity: 0.6;
  cursor: progress;
}

.accent-btn {
  padding: 0.32rem 0.7rem;
  border-radius: 5px;
  border: 1px solid #2dd4bf;
  background: #2dd4bf;
  color: #0e1117;
  font-size: 0.76rem;
  font-weight: 700;
  cursor: pointer;
}

.ghost-btn {
  padding: 0.32rem 0.6rem;
  border-radius: 5px;
  border: 1px solid var(--daw-border, #262d3a);
  background: #1b2230;
  color: var(--daw-text, #f0f4f8);
  font-size: 0.75rem;
  font-weight: 600;
  cursor: pointer;
}

.danger-text {
  color: #fca5a5;
}

.error-banner {
  margin: 0;
  padding: 0.45rem 0.6rem;
  border-radius: 6px;
  border: 1px solid rgba(239, 68, 68, 0.5);
  background: rgba(239, 68, 68, 0.12);
  color: #fecaca;
  font-size: 0.78rem;
}

.progress-banner {
  margin: 0;
  padding: 0.45rem 0.6rem;
  border-radius: 6px;
  border: 1px solid rgba(56, 189, 248, 0.4);
  background: rgba(56, 189, 248, 0.1);
  color: #bae6fd;
  font-size: 0.78rem;
}

.success-banner {
  margin: 0;
  padding: 0.45rem 0.6rem;
  border-radius: 6px;
  border: 1px solid rgba(34, 197, 94, 0.45);
  background: rgba(34, 197, 94, 0.12);
  color: #bbf7d0;
  font-size: 0.78rem;
}

.apply-progress {
  margin: 0.45rem 0 0;
  padding: 0.4rem 0.55rem;
  border-radius: 6px;
  border: 1px solid rgba(56, 189, 248, 0.4);
  background: rgba(56, 189, 248, 0.1);
  color: #bae6fd;
  font-size: 0.76rem;
}

.arrangement-strip {
  display: flex;
  flex-wrap: wrap;
  gap: 0.32rem;
  padding: 0.35rem 0.45rem;
  border-radius: 6px;
  border: 1px solid var(--daw-border, #262d3a);
  background: #141923;
}

.arrangement-chip {
  display: inline-flex;
  align-items: center;
  gap: 0.25rem;
  padding: 0.14rem 0.42rem;
  border-radius: 4px;
  font-size: 0.7rem;
  font-weight: 600;
  background: rgba(148, 163, 184, 0.16);
  color: #e2e8f0;
  border: 1px solid rgba(148, 163, 184, 0.3);
}

.arrangement-chip em {
  font-style: normal;
  opacity: 0.72;
  font-weight: 500;
}

.arrangement-chip.sec-intro {
  border-color: rgba(56, 189, 248, 0.45);
  color: #bae6fd;
}

.arrangement-chip.sec-verse {
  border-color: rgba(45, 212, 191, 0.45);
  color: #99f6e4;
}

.arrangement-chip.sec-chorus {
  border-color: rgba(167, 139, 250, 0.55);
  color: #ddd6fe;
  background: rgba(167, 139, 250, 0.14);
}

.arrangement-chip.sec-beat_switch {
  border-color: rgba(251, 113, 133, 0.6);
  color: #fecdd3;
  background: rgba(251, 113, 133, 0.15);
}

.arrangement-chip.sec-outro {
  border-color: rgba(148, 163, 184, 0.4);
  color: #cbd5e1;
}

.preview-card {
  display: flex;
  flex-direction: column;
  gap: 0.55rem;
  padding: 0.65rem;
  border-radius: 8px;
  border: 1px solid var(--daw-border, #262d3a);
  background: #0e1117;
}

.preview-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 0.5rem;
}

.preview-title-col {
  display: flex;
  flex-direction: column;
  gap: 0.18rem;
}

.preview-title-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.45rem;
}

.gen-badge {
  display: inline-flex;
  align-items: center;
  padding: 0.12rem 0.48rem;
  border-radius: 999px;
  font-size: 0.69rem;
  font-weight: 600;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
}

.badge-live {
  background: rgba(34, 197, 94, 0.16);
  border: 1px solid rgba(74, 222, 128, 0.45);
  color: #86efac;
}

.badge-fallback {
  background: rgba(245, 158, 11, 0.16);
  border: 1px solid rgba(251, 191, 36, 0.45);
  color: #fde68a;
}

.fallback-reason {
  display: block;
  font-size: 0.71rem;
  color: #fbbf24;
}

.sub-meta {
  display: block;
  font-size: 0.72rem;
  color: var(--daw-text-muted, #94a3b8);
}

.preview-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 0.35rem;
}

.context-summary {
  display: flex;
  flex-direction: column;
  gap: 0.35rem;
  padding: 0.45rem 0.55rem;
  border-radius: 6px;
  background: #161b22;
  border: 1px solid var(--daw-border, #262d3a);
}

.context-badges,
.chord-strip {
  display: flex;
  flex-wrap: wrap;
  gap: 0.35rem;
}

.ctx-pill {
  font-size: 0.72rem;
  color: #93c5fd;
  background: rgba(59, 130, 246, 0.14);
  border: 1px solid rgba(59, 130, 246, 0.35);
  border-radius: 4px;
  padding: 0.12rem 0.4rem;
}

.chord-chip {
  font-size: 0.72rem;
  color: #fde68a;
  background: rgba(245, 158, 11, 0.12);
  border: 1px solid rgba(245, 158, 11, 0.35);
  border-radius: 4px;
  padding: 0.12rem 0.4rem;
}

.parts-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 0.3rem;
}

.part-row {
  display: flex;
  align-items: center;
  gap: 0.45rem;
  padding: 0.32rem 0.5rem;
  border-radius: 5px;
  background: #161b22;
  font-size: 0.77rem;
}

.part-dot {
  width: 9px;
  height: 9px;
  border-radius: 50%;
  flex-shrink: 0;
}

.part-name {
  font-weight: 600;
  color: var(--daw-text, #f0f4f8);
}

.part-tag {
  padding: 0.08rem 0.35rem;
  border-radius: 4px;
  background: #232b38;
  color: var(--daw-text-muted, #94a3b8);
  font-size: 0.68rem;
  text-transform: uppercase;
}

.preset-tag {
  text-transform: none;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  color: #c4b5fd;
  background: rgba(167, 139, 250, 0.12);
}

.part-stat {
  margin-left: auto;
  font-size: 0.72rem;
  color: #2dd4bf;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
}

.part-insert {
  font-size: 0.7rem;
  padding: 0.08rem 0.35rem;
  border-radius: 4px;
  background: rgba(255, 122, 47, 0.15);
  color: #ffb178;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
}

.generated-audio-card {
  display: flex;
  flex-direction: column;
  gap: 0.4rem;
  padding: 0.5rem 0.6rem;
  border-radius: 6px;
  border: 1px solid rgba(45, 212, 191, 0.35);
  background: rgba(45, 212, 191, 0.06);
}

.generated-audio-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 0.4rem;
}

.generated-audio-meta {
  font-size: 0.73rem;
  font-weight: 600;
  color: #99f6e4;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
}

.audio-download-link {
  text-decoration: none;
}

.generated-audio-player {
  width: 100%;
  height: 34px;
}

.generated-audio-notes {
  margin: 0;
  font-size: 0.72rem;
  color: var(--daw-text-muted, #94a3b8);
  white-space: pre-line;
}
</style>

<script setup lang="ts">
import { onMounted, ref, watch } from "vue";

import {
  type ChordItem,
  type ChordSuggestResponse,
  type MidiNote,
  type QuotaInfo,
  generateMelody,
  getAiQuota,
  suggestChords,
} from "../lib/api";
import { useAuthStore } from "../stores/auth";
import { useTimelineStore } from "../stores/timeline";

const MOODS = ["uplifting", "melancholic", "jazzy", "driving", "ambient"];

const auth = useAuthStore();
const timeline = useTimelineStore();

const quota = ref<QuotaInfo | null>(null);
const melodyPrompt = ref("");
const melodyBars = ref(4);
const generatingMelody = ref(false);
const melodyStatus = ref<string | null>(null);
const melodyError = ref<string | null>(null);

const chordKey = ref(timeline.project?.key ?? "C major");
const chordMood = ref("uplifting");
const chordBars = ref(4);
const loadingChords = ref(false);
const chordResult = ref<ChordSuggestResponse | null>(null);
const chordError = ref<string | null>(null);

watch(
  () => timeline.project?.key,
  (nextKey) => {
    if (nextKey) {
      chordKey.value = nextKey;
    }
  },
);

async function refreshQuota(): Promise<void> {
  if (!auth.accessToken) return;
  try {
    quota.value = await getAiQuota(auth.accessToken);
  } catch {
    // Non-blocking on initial mount.
  }
}

async function handleGenerateMelody(): Promise<void> {
  if (!auth.accessToken || !timeline.project || !melodyPrompt.value.trim()) return;
  generatingMelody.value = true;
  melodyError.value = null;
  melodyStatus.value = null;

  try {
    const res = await generateMelody(auth.accessToken, {
      prompt: melodyPrompt.value.trim(),
      key: timeline.project.key,
      bpm: timeline.project.bpm,
      bars: melodyBars.value,
      time_signature: timeline.project.time_signature,
    });
    quota.value = res.quota;
    const lengthBeats = melodyBars.value * 4;
    timeline.addGeneratedMidiTrack(
      `AI Melody (${res.provider})`,
      melodyPrompt.value.trim().slice(0, 48),
      res.notes,
      lengthBeats,
    );
    const usagePart = res.usage?.total_tokens ? `, ${res.usage.total_tokens} tokens` : "";
    const fallbackPart =
      res.used_fallback && res.fallback_reason ? ` — ${res.fallback_reason}` : "";
    const warnNote = !fallbackPart && res.warnings.length > 0 ? ` — ${res.warnings[0]}` : "";
    const sourceLabel = res.used_fallback ? "Fallback engine" : `${res.provider}${usagePart}`;
    melodyStatus.value = `Added ${res.notes.length} notes (${sourceLabel}, attempt ${res.attempts})${fallbackPart}${warnNote}`;
  } catch (err) {
    melodyError.value = err instanceof Error ? err.message : "Failed to generate melody.";
  } finally {
    generatingMelody.value = false;
  }
}

async function handleSuggestChords(varyWithLlm: boolean): Promise<void> {
  if (!auth.accessToken) return;
  loadingChords.value = true;
  chordError.value = null;

  try {
    const res = await suggestChords(auth.accessToken, {
      key: chordKey.value,
      mood: chordMood.value,
      bars: chordBars.value,
      vary_with_llm: varyWithLlm,
    });
    chordResult.value = res;
    if (res.quota) {
      quota.value = res.quota;
    }
  } catch (err) {
    chordError.value = err instanceof Error ? err.message : "Failed to suggest chords.";
  } finally {
    loadingChords.value = false;
  }
}

function chordsToMidiNotes(chords: ChordItem[]): MidiNote[] {
  const notes: MidiNote[] = [];
  for (const chord of chords) {
    for (const pitch of chord.midi_notes) {
      notes.push({
        pitch,
        start: chord.start_beat,
        duration: Math.max(0.25, chord.duration_beats - 0.1),
        velocity: 0.78,
      });
    }
  }
  return notes;
}

function addChordsToTimeline(label: string, chords: ChordItem[]): void {
  const notes = chordsToMidiNotes(chords);
  const lengthBeats = chords.reduce((max, c) => Math.max(max, c.start_beat + c.duration_beats), 4);
  timeline.addGeneratedMidiTrack(
    label,
    `${chordKey.value} (${chordMood.value})`,
    notes,
    lengthBeats,
  );
}

onMounted(() => {
  void refreshQuota();
});
</script>

<template>
  <section class="ai-grid">
    <div class="card ai-card">
      <div class="ai-header">
        <h3>AI Melody Generator</h3>
        <span v-if="quota" class="quota-pill">
          Quota: {{ quota.used }}/{{ quota.limit }} today
        </span>
      </div>

      <form class="ai-form" @submit.prevent="handleGenerateMelody">
        <label class="field">
          <span>Prompt</span>
          <input
            v-model="melodyPrompt"
            type="text"
            placeholder="e.g. bright synthwave arpeggio lead"
            maxlength="300"
            required
          />
        </label>

        <div class="ai-row">
          <label class="field compact">
            <span>Bars</span>
            <select v-model.number="melodyBars">
              <option :value="2">2 bars</option>
              <option :value="4">4 bars</option>
              <option :value="8">8 bars</option>
            </select>
          </label>

          <button type="submit" class="btn primary" :disabled="generatingMelody">
            {{ generatingMelody ? "Generating…" : "Generate MIDI Melody" }}
          </button>
        </div>
      </form>

      <p v-if="melodyStatus" class="feedback ok">{{ melodyStatus }}</p>
      <p v-if="melodyError" class="feedback error" role="alert">{{ melodyError }}</p>
    </div>

    <div class="card ai-card">
      <div class="ai-header">
        <h3>Chord Suggester (music21)</h3>
        <span class="muted">Works offline &amp; without LLM</span>
      </div>

      <div class="ai-row">
        <label class="field compact">
          <span>Key</span>
          <input v-model="chordKey" type="text" maxlength="32" />
        </label>

        <label class="field compact">
          <span>Mood</span>
          <select v-model="chordMood">
            <option v-for="m in MOODS" :key="m" :value="m">{{ m }}</option>
          </select>
        </label>

        <button
          type="button"
          class="btn secondary"
          :disabled="loadingChords"
          @click="handleSuggestChords(false)"
        >
          Suggest Chords
        </button>

        <button
          type="button"
          class="btn primary"
          :disabled="loadingChords"
          @click="handleSuggestChords(true)"
        >
          Explain / Vary
        </button>
      </div>

      <p v-if="chordError" class="feedback error" role="alert">{{ chordError }}</p>

      <div v-if="chordResult" class="chord-results">
        <div class="chord-strip">
          <div v-for="(c, i) in chordResult.chords" :key="i" class="chord-chip">
            <strong>{{ c.symbol }}</strong>
            <span>{{ c.roman }}</span>
          </div>
          <button
            type="button"
            class="btn ghost small"
            @click="addChordsToTimeline('Chords (music21)', chordResult.chords)"
          >
            + Add to Timeline
          </button>
        </div>
        <p class="muted">{{ chordResult.explanation }}</p>

        <template v-if="chordResult.variation_chords">
          <div class="chord-strip">
            <div v-for="(c, i) in chordResult.variation_chords" :key="i" class="chord-chip alt">
              <strong>{{ c.symbol }}</strong>
              <span>{{ c.roman }}</span>
            </div>
            <button
              type="button"
              class="btn ghost small"
              @click="addChordsToTimeline('Chord Variation', chordResult.variation_chords)"
            >
              + Add Variation
            </button>
          </div>
          <p v-if="chordResult.variation_explanation" class="muted">
            {{ chordResult.variation_explanation }}
          </p>
        </template>
      </div>
    </div>
  </section>
</template>

<style scoped>
.ai-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(320px, 1fr));
  gap: 1.25rem;
}

.ai-card {
  display: grid;
  gap: 0.85rem;
  align-content: start;
}

.ai-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 0.75rem;
}

.ai-header h3 {
  margin: 0;
  font-size: 1rem;
}

.quota-pill {
  padding: 0.15rem 0.55rem;
  border-radius: 999px;
  border: 1px solid #2b3447;
  background: #101521;
  font-size: 0.75rem;
  color: #5eead4;
}

.ai-form {
  display: grid;
  gap: 0.75rem;
}

.ai-row {
  display: flex;
  align-items: flex-end;
  gap: 0.65rem;
  flex-wrap: wrap;
}

.field.compact {
  min-width: 110px;
}

.chord-results {
  display: grid;
  gap: 0.55rem;
}

.chord-strip {
  display: flex;
  align-items: center;
  gap: 0.5rem;
  flex-wrap: wrap;
}

.chord-chip {
  display: inline-flex;
  flex-direction: column;
  align-items: center;
  min-width: 56px;
  padding: 0.35rem 0.6rem;
  border: 1px solid #2dd4bf;
  border-radius: 6px;
  background: rgba(20, 184, 166, 0.15);
  font-size: 0.85rem;
}

.chord-chip.alt {
  border-color: #38bdf8;
  background: rgba(56, 189, 248, 0.15);
}

.chord-chip span {
  font-size: 0.72rem;
  color: #9ba5b8;
}

.btn.small {
  padding: 0.3rem 0.6rem;
  font-size: 0.78rem;
}

.feedback.ok {
  margin: 0;
  font-size: 0.85rem;
  color: #5eead4;
}
</style>

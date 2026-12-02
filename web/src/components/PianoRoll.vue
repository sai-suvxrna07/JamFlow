<script setup lang="ts">
import { computed, ref } from "vue";

import type { Clip } from "../lib/api";
import { midiPitchToNoteName } from "../lib/audioEngine";

const props = defineProps<{
  clip: Clip;
}>();

const emit = defineEmits<{
  (
    e: "toggle-note",
    payload: { pitch: number; start: number; duration: number; velocity: number },
  ): void;
}>();

const stepDuration = ref(0.5);
const noteVelocity = ref(0.85);

// Two octaves from C5 (72) down to C3 (48).
const pitches = Array.from({ length: 25 }, (_, i) => 72 - i);

const steps = computed(() => {
  const stepSize = 0.5;
  const totalSteps = Math.max(8, Math.min(32, Math.round(props.clip.length_beats / stepSize)));
  return Array.from({ length: totalSteps }, (_, i) => i * stepSize);
});

function hasNote(pitch: number, start: number): boolean {
  return (props.clip.midi_json ?? []).some(
    (note) => note.pitch === pitch && Math.abs(note.start - start) < 0.001,
  );
}

function isBlackKey(pitch: number): boolean {
  return [1, 3, 6, 8, 10].includes(pitch % 12);
}

function handleCellClick(pitch: number, start: number): void {
  emit("toggle-note", {
    pitch,
    start,
    duration: stepDuration.value,
    velocity: noteVelocity.value,
  });
}
</script>

<template>
  <div class="piano-roll">
    <div class="roll-toolbar">
      <strong>Piano Roll — {{ clip.name }}</strong>
      <div class="roll-controls">
        <label class="inline-field">
          <span>Note len</span>
          <select v-model.number="stepDuration">
            <option :value="0.25">1/16</option>
            <option :value="0.5">1/8</option>
            <option :value="1">1/4</option>
            <option :value="2">1/2</option>
          </select>
        </label>
        <label class="inline-field">
          <span>Vel {{ Math.round(noteVelocity * 100) }}%</span>
          <input v-model.number="noteVelocity" type="range" min="0.2" max="1" step="0.05" />
        </label>
        <span class="muted">{{ (clip.midi_json ?? []).length }} notes</span>
      </div>
    </div>

    <div class="grid-scroll">
      <div class="roll-grid">
        <div v-for="pitch in pitches" :key="pitch" class="pitch-row">
          <span class="pitch-label" :class="{ black: isBlackKey(pitch) }">
            {{ midiPitchToNoteName(pitch) }}
          </span>
          <div class="cells">
            <button
              v-for="start in steps"
              :key="start"
              type="button"
              class="cell"
              :class="{
                active: hasNote(pitch, start),
                beat: Math.abs(start % 1) < 0.001,
                black: isBlackKey(pitch),
              }"
              :aria-label="`${midiPitchToNoteName(pitch)} at beat ${start}`"
              @click="handleCellClick(pitch, start)"
            />
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.piano-roll {
  display: grid;
  gap: 0.75rem;
}

.roll-toolbar {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 1rem;
  flex-wrap: wrap;
}

.roll-controls {
  display: flex;
  align-items: center;
  gap: 1rem;
  flex-wrap: wrap;
}

.inline-field {
  display: inline-flex;
  align-items: center;
  gap: 0.4rem;
  font-size: 0.8rem;
  color: #b4bdce;
}

.inline-field select {
  padding: 0.25rem 0.45rem;
  border: 1px solid #2c3345;
  border-radius: 5px;
  background: #0e1118;
  color: #f2f4f8;
}

.grid-scroll {
  overflow-x: auto;
  border: 1px solid #242936;
  border-radius: 8px;
  background: #0c0f16;
}

.roll-grid {
  display: grid;
  min-width: 560px;
}

.pitch-row {
  display: grid;
  grid-template-columns: 48px 1fr;
  border-bottom: 1px solid #171c28;
}

.pitch-label {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  padding-right: 0.45rem;
  font-size: 0.7rem;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  color: #9ba5b8;
  background: #141925;
  border-right: 1px solid #242936;
}

.pitch-label.black {
  background: #0f131c;
  color: #6b7488;
}

.cells {
  display: grid;
  grid-auto-flow: column;
  grid-auto-columns: minmax(26px, 1fr);
}

.cell {
  height: 20px;
  padding: 0;
  border: 0;
  border-right: 1px solid #171c28;
  background: #111520;
  cursor: pointer;
}

.cell.black {
  background: #0d1018;
}

.cell.beat {
  border-left: 1px solid #252c3e;
}

.cell:hover {
  background: #1f2b3c;
}

.cell.active {
  background: #14b8a6;
}
</style>

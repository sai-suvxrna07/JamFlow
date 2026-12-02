import type { MidiNote } from "../api";

export const MIN_MIDI_PITCH = 12; // C0
export const MAX_MIDI_PITCH = 119; // B8
export const TOTAL_PIANO_ROWS = MAX_MIDI_PITCH - MIN_MIDI_PITCH + 1; // 108

const NOTE_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"];
const BLACK_KEY_SET = new Set([1, 3, 6, 8, 10]);

const TONIC_MAP: Record<string, number> = {
  c: 0,
  "b#": 0,
  "c#": 1,
  db: 1,
  d: 2,
  "d#": 3,
  eb: 3,
  e: 4,
  fb: 4,
  f: 5,
  "e#": 5,
  "f#": 6,
  gb: 6,
  g: 7,
  "g#": 8,
  ab: 8,
  a: 9,
  "a#": 10,
  bb: 10,
  b: 11,
  cb: 11,
};

const SCALE_INTERVALS: Record<string, number[]> = {
  major: [0, 2, 4, 5, 7, 9, 11],
  ionian: [0, 2, 4, 5, 7, 9, 11],
  minor: [0, 2, 3, 5, 7, 8, 10],
  aeolian: [0, 2, 3, 5, 7, 8, 10],
  "harmonic minor": [0, 2, 3, 5, 7, 8, 11],
  dorian: [0, 2, 3, 5, 7, 9, 10],
  phrygian: [0, 1, 3, 5, 7, 8, 10],
  lydian: [0, 2, 4, 6, 7, 9, 11],
  mixolydian: [0, 2, 4, 5, 7, 9, 10],
  pentatonic: [0, 2, 4, 7, 9],
  "minor pentatonic": [0, 3, 5, 7, 10],
};

export function midiToLabel(pitch: number): string {
  const pc = ((pitch % 12) + 12) % 12;
  const octave = Math.floor(pitch / 12) - 1;
  return `${NOTE_NAMES[pc]}${octave}`;
}

export function isBlackKey(pitch: number): boolean {
  return BLACK_KEY_SET.has(((pitch % 12) + 12) % 12);
}

/**
 * Parses a key string like "C major", "F# minor", "Bb dorian" into a set of pitch classes (0..11).
 */
export function getScalePitchClasses(projectKey: string): Set<number> {
  const cleaned = (projectKey || "C major").trim().toLowerCase();
  const match = cleaned.match(/^([a-g][#b]?)\s*(.*)$/);
  if (!match) {
    return new Set(SCALE_INTERVALS.major);
  }
  const tonic = TONIC_MAP[match[1] ?? "c"] ?? 0;
  const modeRaw = (match[2] ?? "major").trim() || "major";
  let intervals = SCALE_INTERVALS[modeRaw];
  if (!intervals) {
    if (modeRaw.startsWith("min") || modeRaw === "m") {
      intervals = SCALE_INTERVALS.minor;
    } else {
      intervals = SCALE_INTERVALS.major;
    }
  }
  return new Set(intervals.map((step) => (tonic + step) % 12));
}

export function isPitchInScale(pitch: number, scalePitchClasses: Set<number>): boolean {
  return scalePitchClasses.has(((pitch % 12) + 12) % 12);
}

export function snapBeat(beat: number, gridBeats: number): number {
  if (gridBeats <= 0) return Math.max(0, Number(beat.toFixed(4)));
  return Math.max(0, Number((Math.round(beat / gridBeats) * gridBeats).toFixed(4)));
}

export function floorBeat(beat: number, gridBeats: number): number {
  if (gridBeats <= 0) return Math.max(0, Number(beat.toFixed(4)));
  return Math.max(0, Number((Math.floor(beat / gridBeats) * gridBeats).toFixed(4)));
}

export function beatToX(beat: number, pxPerBeat: number): number {
  return beat * pxPerBeat;
}

export function xToBeat(x: number, pxPerBeat: number): number {
  return Math.max(0, x / Math.max(1, pxPerBeat));
}

export function pitchToY(pitch: number, rowHeight: number): number {
  return (MAX_MIDI_PITCH - pitch) * rowHeight;
}

export function yToPitch(y: number, rowHeight: number): number {
  const raw = MAX_MIDI_PITCH - Math.floor(y / Math.max(1, rowHeight));
  return Math.max(MIN_MIDI_PITCH, Math.min(MAX_MIDI_PITCH, raw));
}

export interface NoteHitResult {
  index: number;
  region: "body" | "resize-right";
}

export function hitTestNote(
  notes: MidiNote[],
  x: number,
  y: number,
  pxPerBeat: number,
  rowHeight: number,
  resizeHandlePx = 8,
): NoteHitResult | null {
  for (let i = notes.length - 1; i >= 0; i--) {
    const note = notes[i]!;
    const nx = beatToX(note.start, pxPerBeat);
    const nw = Math.max(6, beatToX(note.duration, pxPerBeat));
    const ny = pitchToY(note.pitch, rowHeight);
    if (x >= nx && x <= nx + nw && y >= ny && y <= ny + rowHeight) {
      const isRightEdge = x >= nx + nw - Math.min(resizeHandlePx, nw * 0.4);
      return { index: i, region: isRightEdge ? "resize-right" : "body" };
    }
  }
  return null;
}

export function selectNotesInRect(
  notes: MidiNote[],
  rect: { x1: number; y1: number; x2: number; y2: number },
  pxPerBeat: number,
  rowHeight: number,
): number[] {
  const minX = Math.min(rect.x1, rect.x2);
  const maxX = Math.max(rect.x1, rect.x2);
  const minY = Math.min(rect.y1, rect.y2);
  const maxY = Math.max(rect.y1, rect.y2);
  const selected: number[] = [];

  notes.forEach((note, idx) => {
    const nx = beatToX(note.start, pxPerBeat);
    const nw = Math.max(4, beatToX(note.duration, pxPerBeat));
    const ny = pitchToY(note.pitch, rowHeight);
    const overlaps = nx + nw >= minX && nx <= maxX && ny + rowHeight >= minY && ny <= maxY;
    if (overlaps) selected.push(idx);
  });
  return selected;
}

export function quantizeNotes(
  notes: MidiNote[],
  gridBeats: number,
  selectedIndices?: Set<number>,
  maxBeats?: number,
): MidiNote[] {
  if (gridBeats <= 0) return notes.map((n) => ({ ...n }));
  return notes.map((note, idx) => {
    if (selectedIndices && selectedIndices.size > 0 && !selectedIndices.has(idx)) {
      return { ...note };
    }
    const qStart = snapBeat(note.start, gridBeats);
    const clampedStart =
      maxBeats !== undefined ? Math.min(qStart, Math.max(0, maxBeats - gridBeats)) : qStart;
    const qDur = Math.max(gridBeats, snapBeat(note.duration, gridBeats));
    return {
      ...note,
      start: clampedStart,
      duration:
        maxBeats !== undefined
          ? Math.min(qDur, Math.max(gridBeats, maxBeats - clampedStart))
          : qDur,
    };
  });
}

export function transposeNotes(
  notes: MidiNote[],
  semitones: number,
  selectedIndices?: Set<number>,
): MidiNote[] {
  return notes.map((note, idx) => {
    if (selectedIndices && selectedIndices.size > 0 && !selectedIndices.has(idx)) {
      return { ...note };
    }
    return {
      ...note,
      pitch: Math.max(MIN_MIDI_PITCH, Math.min(MAX_MIDI_PITCH, note.pitch + semitones)),
    };
  });
}

export function duplicateNotes(
  notes: MidiNote[],
  selectedIndices?: Set<number>,
  shiftBeats?: number,
): { notes: MidiNote[]; addedIndices: number[] } {
  const targets =
    selectedIndices && selectedIndices.size > 0
      ? notes.filter((_, idx) => selectedIndices.has(idx))
      : notes;
  if (targets.length === 0) {
    return { notes: notes.map((n) => ({ ...n })), addedIndices: [] };
  }
  const minStart = Math.min(...targets.map((n) => n.start));
  const maxEnd = Math.max(...targets.map((n) => n.start + n.duration));
  const delta = shiftBeats ?? Math.max(0.25, maxEnd - minStart);

  const next = notes.map((n) => ({ ...n }));
  const addedIndices: number[] = [];
  for (const note of targets) {
    addedIndices.push(next.length);
    next.push({
      ...note,
      start: Number((note.start + delta).toFixed(4)),
    });
  }
  return { notes: next, addedIndices };
}

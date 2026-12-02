import { Midi } from "@tonejs/midi";

import type { Track } from "./api";

export function parseTimeSignature(timeSignature: string): [number, number] {
  const parts = timeSignature.split("/").map((part) => Number.parseInt(part.trim(), 10));
  if (parts.length === 2 && Number.isFinite(parts[0]) && Number.isFinite(parts[1])) {
    const num = parts[0] ?? 4;
    const den = parts[1] ?? 4;
    if (num > 0 && den > 0) {
      return [num, den];
    }
  }
  return [4, 4];
}

export function exportTracksToMidiBytes(
  projectTitle: string,
  bpm: number,
  timeSignature: string,
  tracks: Track[],
): Uint8Array {
  const midi = new Midi();
  midi.header.name = projectTitle || "Musico Sketch";
  midi.header.setTempo(bpm);

  const [num, den] = parseTimeSignature(timeSignature);
  midi.header.timeSignatures.push({
    ticks: 0,
    timeSignature: [num, den],
  });

  const secondsPerBeat = 60 / bpm;

  for (const track of tracks) {
    if (track.kind !== "midi") {
      continue;
    }

    const midiTrack = midi.addTrack();
    midiTrack.name = track.name;

    for (const clip of track.clips) {
      const notes = clip.midi_json ?? [];
      for (const note of notes) {
        const absoluteStartBeats = clip.start_beat + note.start;
        midiTrack.addNote({
          midi: Math.max(0, Math.min(127, Math.round(note.pitch))),
          time: absoluteStartBeats * secondsPerBeat,
          duration: Math.max(0.01, note.duration * secondsPerBeat),
          velocity: Math.max(0.01, Math.min(1, note.velocity)),
        });
      }
    }
  }

  return midi.toArray();
}

export function parseMidiBytes(bytes: Uint8Array): Midi {
  return new Midi(bytes);
}

export function downloadProjectMidi(
  projectTitle: string,
  bpm: number,
  timeSignature: string,
  tracks: Track[],
): Uint8Array {
  const bytes = exportTracksToMidiBytes(projectTitle, bpm, timeSignature, tracks);
  const safeName =
    projectTitle
      .trim()
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, "-")
      .replace(/^-|-$/g, "") || "musico-project";

  const copy = new Uint8Array(bytes.length);
  copy.set(bytes);
  const blob = new Blob([copy.buffer], { type: "audio/midi" });
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = `${safeName}.mid`;
  document.body.appendChild(anchor);
  anchor.click();
  document.body.removeChild(anchor);
  URL.revokeObjectURL(url);
  return bytes;
}

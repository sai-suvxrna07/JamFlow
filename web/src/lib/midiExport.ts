import { Midi } from "@tonejs/midi";

import type { Channel, Pattern, PlaylistLane, Track } from "./api";
import { compilePatternSchedule, compileSongSchedule } from "./audio/scheduler";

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
  midi.header.name = projectTitle || "Musicly Sketch";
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

export function exportSongToMidiBytes(
  projectTitle: string,
  bpm: number,
  timeSignature: string,
  lanes: PlaylistLane[],
  patterns: Pattern[],
  channels: Channel[],
  projectSwing = 0,
): Uint8Array {
  const midi = new Midi();
  midi.header.name = projectTitle || "Musicly Song";
  midi.header.setTempo(bpm);

  const [num, den] = parseTimeSignature(timeSignature);
  midi.header.timeSignatures.push({
    ticks: 0,
    timeSignature: [num, den],
  });

  const secondsPerBeat = 60 / Math.max(20, bpm);
  const songSchedule = compileSongSchedule(lanes, patterns, channels, projectSwing);
  const hasPlaylistNotes = songSchedule.notes.length > 0;
  const fallbackEvents =
    !hasPlaylistNotes && patterns.length > 0
      ? compilePatternSchedule(patterns[0]!, channels, projectSwing)
      : [];
  const allEvents = hasPlaylistNotes ? songSchedule.notes : fallbackEvents;

  const eventsByChannel = new Map<string, typeof allEvents>();
  for (const ev of allEvents) {
    const list = eventsByChannel.get(ev.channelId) ?? [];
    list.push(ev);
    eventsByChannel.set(ev.channelId, list);
  }

  for (const channel of channels) {
    const chEvents = eventsByChannel.get(channel.id);
    if (!chEvents || chEvents.length === 0) continue;
    const midiTrack = midi.addTrack();
    midiTrack.name = channel.name;
    for (const ev of chEvents) {
      midiTrack.addNote({
        midi: Math.max(0, Math.min(127, Math.round(ev.pitch))),
        time: Math.max(0, ev.beat * secondsPerBeat),
        duration: Math.max(0.01, ev.durationBeats * secondsPerBeat),
        velocity: Math.max(0.01, Math.min(1, ev.velocity)),
      });
    }
  }

  return midi.toArray();
}

export function downloadSongMidi(
  projectTitle: string,
  bpm: number,
  timeSignature: string,
  lanes: PlaylistLane[],
  patterns: Pattern[],
  channels: Channel[],
  projectSwing = 0,
): Uint8Array {
  const bytes = exportSongToMidiBytes(
    projectTitle,
    bpm,
    timeSignature,
    lanes,
    patterns,
    channels,
    projectSwing,
  );
  const safeName =
    projectTitle
      .trim()
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, "-")
      .replace(/^-|-$/g, "") || "musico-song";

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

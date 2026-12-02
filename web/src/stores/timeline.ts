import { defineStore } from "pinia";
import { computed, ref } from "vue";

import {
  getTimeline,
  saveTimeline as apiSaveTimeline,
  type Clip,
  type MidiNote,
  type Project,
  type StemOutputItem,
  type Track,
} from "../lib/api";
import { TimelineAudioEngine } from "../lib/audioEngine";
import { downloadProjectMidi } from "../lib/midiExport";
import { useAuthStore } from "./auth";

function createLocalId(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return crypto.randomUUID();
  }
  return "xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx".replace(/[xy]/g, (char) => {
    const rand = Math.floor(Math.random() * 16);
    const value = char === "x" ? rand : (rand & 0x3) | 0x8;
    return value.toString(16);
  });
}

export const useTimelineStore = defineStore("timeline", () => {
  const project = ref<Project | null>(null);
  const tracks = ref<Track[]>([]);
  const selectedClipId = ref<string | null>(null);
  const loading = ref(false);
  const saving = ref(false);
  const dirty = ref(false);
  const error = ref<string | null>(null);

  // Local object URLs for browser-uploaded preview audio files (keyed by clip.id).
  const localAudioUrls = ref<Record<string, string>>({});

  // Transport state.
  const isPlaying = ref(false);
  const loopEnabled = ref(true);
  const loopEndBeat = ref(16);
  const playheadBeat = ref(0);

  const engine = new TimelineAudioEngine();
  let playheadTimer: number | null = null;

  const selectedClipContext = computed<{ track: Track; clip: Clip } | null>(() => {
    if (!selectedClipId.value) return null;
    for (const track of tracks.value) {
      const clip = track.clips.find((item) => item.id === selectedClipId.value);
      if (clip) {
        return { track, clip };
      }
    }
    return null;
  });

  function requireToken(): string {
    const auth = useAuthStore();
    if (!auth.accessToken) {
      throw new Error("You must be signed in to open the studio.");
    }
    return auth.accessToken;
  }

  async function loadTimeline(projectId: string): Promise<void> {
    stopPlayback();
    loading.value = true;
    error.value = null;
    try {
      const token = requireToken();
      const response = await getTimeline(token, projectId);
      project.value = response.project;
      tracks.value = response.tracks;
      dirty.value = false;
      const firstClip = response.tracks[0]?.clips[0] ?? null;
      selectedClipId.value = firstClip?.id ?? null;
    } catch (err) {
      error.value = err instanceof Error ? err.message : "Failed to load project timeline.";
    } finally {
      loading.value = false;
    }
  }

  async function saveTimeline(): Promise<boolean> {
    if (!project.value) return false;
    saving.value = true;
    error.value = null;
    try {
      const token = requireToken();
      const saved = await apiSaveTimeline(token, project.value.id, {
        title: project.value.title,
        bpm: project.value.bpm,
        key: project.value.key,
        time_signature: project.value.time_signature,
        tracks: tracks.value.map((track, index) => ({
          id: track.id,
          kind: track.kind,
          name: track.name,
          gain: track.gain,
          muted: track.muted,
          solo: track.solo,
          order: index,
          clips: track.clips.map((clip) => ({
            id: clip.id,
            name: clip.name,
            start_beat: clip.start_beat,
            length_beats: clip.length_beats,
            midi_json: clip.midi_json,
            storage_path: clip.storage_path,
          })),
        })),
      });
      project.value = saved.project;
      tracks.value = saved.tracks;
      dirty.value = false;
      return true;
    } catch (err) {
      error.value = err instanceof Error ? err.message : "Failed to save project timeline.";
      return false;
    } finally {
      saving.value = false;
    }
  }

  function addTrack(kind: "midi" | "audio", name?: string): Track {
    const projectId = project.value?.id ?? createLocalId();
    const count = tracks.value.filter((t) => t.kind === kind).length + 1;
    const trackId = createLocalId();
    const clipId = createLocalId();
    const initialClip: Clip =
      kind === "midi"
        ? {
            id: clipId,
            track_id: trackId,
            name: "Pattern 1",
            start_beat: 0,
            length_beats: 4,
            midi_json: [
              { pitch: 60, start: 0, duration: 1, velocity: 0.85 },
              { pitch: 64, start: 1, duration: 1, velocity: 0.8 },
              { pitch: 67, start: 2, duration: 1, velocity: 0.85 },
              { pitch: 72, start: 3, duration: 1, velocity: 0.9 },
            ],
            storage_path: null,
          }
        : {
            id: clipId,
            track_id: trackId,
            name: "Audio Clip 1",
            start_beat: 0,
            length_beats: 8,
            midi_json: null,
            storage_path: null,
          };

    const track: Track = {
      id: trackId,
      project_id: projectId,
      kind,
      name: name ?? (kind === "midi" ? `MIDI Track ${count}` : `Audio Track ${count}`),
      gain: 1.0,
      muted: false,
      solo: false,
      order: tracks.value.length,
      clips: [initialClip],
    };

    tracks.value = [...tracks.value, track];
    selectedClipId.value = clipId;
    dirty.value = true;
    return track;
  }

  function deleteTrack(trackId: string): void {
    const removed = tracks.value.find((t) => t.id === trackId);
    tracks.value = tracks.value
      .filter((t) => t.id !== trackId)
      .map((t, index) => ({ ...t, order: index }));
    if (removed?.clips.some((c) => c.id === selectedClipId.value)) {
      selectedClipId.value = tracks.value[0]?.clips[0]?.id ?? null;
    }
    dirty.value = true;
    engine.updateMix(tracks.value);
  }

  function addClip(trackId: string): Clip | null {
    const track = tracks.value.find((t) => t.id === trackId);
    if (!track) return null;
    const nextStart = track.clips.reduce(
      (maxEnd, clip) => Math.max(maxEnd, clip.start_beat + clip.length_beats),
      0,
    );
    const clip: Clip = {
      id: createLocalId(),
      track_id: trackId,
      name: `${track.kind === "midi" ? "Pattern" : "Audio"} ${track.clips.length + 1}`,
      start_beat: nextStart,
      length_beats: 4,
      midi_json: track.kind === "midi" ? [] : null,
      storage_path: null,
    };
    track.clips = [...track.clips, clip];
    selectedClipId.value = clip.id;
    dirty.value = true;
    return clip;
  }

  function deleteClip(trackId: string, clipId: string): void {
    const track = tracks.value.find((t) => t.id === trackId);
    if (!track) return;
    track.clips = track.clips.filter((c) => c.id !== clipId);
    if (selectedClipId.value === clipId) {
      selectedClipId.value = track.clips[0]?.id ?? null;
    }
    dirty.value = true;
  }

  function updateTrackMix(
    trackId: string,
    patch: Partial<Pick<Track, "name" | "gain" | "muted" | "solo">>,
  ): void {
    const track = tracks.value.find((t) => t.id === trackId);
    if (!track) return;
    Object.assign(track, patch);
    dirty.value = true;
    engine.updateMix(tracks.value);
  }

  function updateProjectBpm(bpm: number): void {
    if (!project.value) return;
    const clamped = Math.max(20, Math.min(300, Math.round(bpm)));
    project.value.bpm = clamped;
    dirty.value = true;
    engine.setBpm(clamped);
  }

  function toggleMidiNote(
    clipId: string,
    pitch: number,
    start: number,
    duration = 0.5,
    velocity = 0.85,
  ): void {
    for (const track of tracks.value) {
      const clip = track.clips.find((c) => c.id === clipId);
      if (!clip || track.kind !== "midi") continue;
      const notes = [...(clip.midi_json ?? [])];
      const existingIndex = notes.findIndex(
        (n) => n.pitch === pitch && Math.abs(n.start - start) < 0.001,
      );
      if (existingIndex >= 0) {
        notes.splice(existingIndex, 1);
      } else {
        const nextNote: MidiNote = { pitch, start, duration, velocity };
        notes.push(nextNote);
        notes.sort((a, b) => a.start - b.start || a.pitch - b.pitch);
        void engine.previewNote(pitch);
      }
      clip.midi_json = notes;
      dirty.value = true;
      return;
    }
  }

  function updateClipMeta(
    clipId: string,
    patch: Partial<Pick<Clip, "name" | "start_beat" | "length_beats" | "storage_path">>,
  ): void {
    for (const track of tracks.value) {
      const clip = track.clips.find((c) => c.id === clipId);
      if (!clip) continue;
      Object.assign(clip, patch);
      dirty.value = true;
      return;
    }
  }

  function attachLocalAudioFile(clipId: string, file: File): void {
    const prev = localAudioUrls.value[clipId];
    if (prev) {
      URL.revokeObjectURL(prev);
    }
    const objectUrl = URL.createObjectURL(file);
    localAudioUrls.value = { ...localAudioUrls.value, [clipId]: objectUrl };
    updateClipMeta(clipId, {
      name: file.name,
      storage_path: `local://${file.name}`,
    });
  }

  async function togglePlayback(): Promise<void> {
    if (isPlaying.value) {
      stopPlayback();
      return;
    }
    const bpm = project.value?.bpm ?? 120;
    error.value = null;
    try {
      await engine.play(tracks.value, bpm, {
        loopEnabled: loopEnabled.value,
        loopStartBeat: 0,
        loopEndBeat: loopEndBeat.value,
        audioUrlMap: localAudioUrls.value,
      });
      isPlaying.value = true;
      if (typeof window !== "undefined") {
        playheadTimer = window.setInterval(() => {
          playheadBeat.value = engine.getCurrentBeat(project.value?.bpm ?? 120);
        }, 50);
      }
    } catch (err) {
      error.value = err instanceof Error ? err.message : "Audio playback failed.";
      stopPlayback();
    }
  }

  function stopPlayback(): void {
    engine.stop();
    isPlaying.value = false;
    playheadBeat.value = 0;
    if (playheadTimer !== null && typeof window !== "undefined") {
      window.clearInterval(playheadTimer);
      playheadTimer = null;
    }
  }

  function addGeneratedMidiTrack(
    trackName: string,
    clipName: string,
    notes: MidiNote[],
    lengthBeats: number,
  ): Track {
    const trackId = createLocalId();
    const clipId = createLocalId();
    const track: Track = {
      id: trackId,
      project_id: project.value?.id ?? "",
      kind: "midi",
      name: trackName.slice(0, 120),
      gain: 0.9,
      muted: false,
      solo: false,
      order: tracks.value.length,
      clips: [
        {
          id: clipId,
          track_id: trackId,
          name: clipName.slice(0, 120),
          start_beat: 0,
          length_beats: Math.max(4, lengthBeats),
          midi_json: notes.map((n) => ({ ...n })),
          storage_path: null,
        },
      ],
    };
    tracks.value.push(track);
    selectedClipId.value = clipId;
    dirty.value = true;
    return track;
  }

  function addStemTracksToTimeline(stems: StemOutputItem[]): Track[] {
    const bpm = project.value?.bpm ?? 120;
    const created: Track[] = [];
    for (const stem of stems) {
      const trackId = createLocalId();
      const clipId = createLocalId();
      const lengthBeats = Math.max(4, Math.round((stem.duration_s * bpm) / 60));
      const label = stem.name.charAt(0).toUpperCase() + stem.name.slice(1);
      const track: Track = {
        id: trackId,
        project_id: project.value?.id ?? "",
        kind: "audio",
        name: `Stem: ${label}`,
        gain: 0.9,
        muted: false,
        solo: false,
        order: tracks.value.length,
        clips: [
          {
            id: clipId,
            track_id: trackId,
            name: `${label} (${stem.duration_s.toFixed(1)}s)`,
            start_beat: 0,
            length_beats: lengthBeats,
            midi_json: null,
            storage_path: stem.download_url || stem.storage_path,
          },
        ],
      };
      tracks.value.push(track);
      created.push(track);
      selectedClipId.value = clipId;
    }
    if (created.length > 0) {
      dirty.value = true;
    }
    return created;
  }

  function exportMidi(): Uint8Array | null {
    if (!project.value) return null;
    return downloadProjectMidi(
      project.value.title,
      project.value.bpm,
      project.value.time_signature,
      tracks.value,
    );
  }

  function closeStudio(): void {
    stopPlayback();
    for (const url of Object.values(localAudioUrls.value)) {
      URL.revokeObjectURL(url);
    }
    localAudioUrls.value = {};
    project.value = null;
    tracks.value = [];
    selectedClipId.value = null;
    dirty.value = false;
    error.value = null;
  }

  return {
    project,
    tracks,
    selectedClipId,
    selectedClipContext,
    localAudioUrls,
    loading,
    saving,
    dirty,
    error,
    isPlaying,
    loopEnabled,
    loopEndBeat,
    playheadBeat,
    loadTimeline,
    saveTimeline,
    addTrack,
    deleteTrack,
    addClip,
    deleteClip,
    updateTrackMix,
    updateProjectBpm,
    toggleMidiNote,
    updateClipMeta,
    attachLocalAudioFile,
    togglePlayback,
    stopPlayback,
    addGeneratedMidiTrack,
    addStemTracksToTimeline,
    exportMidi,
    closeStudio,
  };
});

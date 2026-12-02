import { defineStore } from "pinia";
import { computed, ref } from "vue";

import {
  type AssetRecord,
  type Channel,
  type ChannelKind,
  getDawProject,
  listAssets,
  type Pattern,
  type PatternChannelData,
  type PatternStep,
  saveDawProject,
} from "../lib/api";
import { dawAudioEngine } from "../lib/audio/dawEngine";
import {
  buildStepFill,
  createEmptySteps,
  resizeSteps,
  stepCountToBeats,
} from "../lib/audio/scheduler";
import { useAuthStore } from "./auth";
import { useTimelineStore } from "./timeline";
import { useWorkspaceStore } from "./workspace";

export interface StarterSample {
  id: string;
  name: string;
  category: "drums" | "bass" | "melodic";
  url: string;
  rootNote: number;
  durationMs: number;
  license: string;
}

export const BUILTIN_STARTER_SAMPLES: StarterSample[] = [
  {
    id: "kick-punch",
    name: "Kick Punch",
    category: "drums",
    url: "/samples/kick-punch.wav",
    rootNote: 60,
    durationMs: 320,
    license: "CC0-1.0",
  },
  {
    id: "kick-808",
    name: "Kick 808",
    category: "drums",
    url: "/samples/kick-808.wav",
    rootNote: 60,
    durationMs: 650,
    license: "CC0-1.0",
  },
  {
    id: "snare-crisp",
    name: "Snare Crisp",
    category: "drums",
    url: "/samples/snare-crisp.wav",
    rootNote: 60,
    durationMs: 240,
    license: "CC0-1.0",
  },
  {
    id: "clap-tight",
    name: "Clap Tight",
    category: "drums",
    url: "/samples/clap-tight.wav",
    rootNote: 60,
    durationMs: 220,
    license: "CC0-1.0",
  },
  {
    id: "hat-closed",
    name: "Closed Hat",
    category: "drums",
    url: "/samples/hat-closed.wav",
    rootNote: 60,
    durationMs: 90,
    license: "CC0-1.0",
  },
  {
    id: "hat-open",
    name: "Open Hat",
    category: "drums",
    url: "/samples/hat-open.wav",
    rootNote: 60,
    durationMs: 380,
    license: "CC0-1.0",
  },
  {
    id: "perc-rim",
    name: "Rim Perc",
    category: "drums",
    url: "/samples/perc-rim.wav",
    rootNote: 60,
    durationMs: 140,
    license: "CC0-1.0",
  },
  {
    id: "tom-low",
    name: "Low Tom",
    category: "drums",
    url: "/samples/tom-low.wav",
    rootNote: 60,
    durationMs: 340,
    license: "CC0-1.0",
  },
  {
    id: "bass-808-c2",
    name: "Sub 808 (C2)",
    category: "bass",
    url: "/samples/bass-808-c2.wav",
    rootNote: 36,
    durationMs: 850,
    license: "CC0-1.0",
  },
  {
    id: "pluck-c4",
    name: "Warm Pluck (C4)",
    category: "melodic",
    url: "/samples/pluck-c4.wav",
    rootNote: 60,
    durationMs: 550,
    license: "CC0-1.0",
  },
];

export const CHANNEL_PALETTE = [
  "#f97316",
  "#2dd4bf",
  "#38bdf8",
  "#a78bfa",
  "#facc15",
  "#fb7185",
  "#84cc16",
];

const PATTERN_PALETTE = ["#2dd4bf", "#38bdf8", "#f59e0b", "#a78bfa", "#fb7185", "#84cc16"];

function createUuid(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return crypto.randomUUID();
  }
  return "xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx".replace(/[xy]/g, (c) => {
    const r = Math.floor(Math.random() * 16);
    const v = c === "x" ? r : (r & 0x3) | 0x8;
    return v.toString(16);
  });
}

function deepClone<T>(value: T): T {
  return JSON.parse(JSON.stringify(value)) as T;
}

export interface DawHistorySnapshot {
  channels: Channel[];
  patterns: Pattern[];
  activePatternId: string | null;
  selectedChannelId: string | null;
}

export const useDawStore = defineStore("daw", () => {
  const projectId = ref<string | null>(null);
  const channels = ref<Channel[]>([]);
  const patterns = ref<Pattern[]>([]);
  const activePatternId = ref<string | null>(null);
  const selectedChannelId = ref<string | null>(null);
  const starterSamples = ref<StarterSample[]>([...BUILTIN_STARTER_SAMPLES]);
  const assets = ref<AssetRecord[]>([]);
  const loading = ref(false);
  const saving = ref(false);
  const dirty = ref(false);
  const error = ref<string | null>(null);

  const isPlayingPattern = ref(false);
  const currentStep = ref<number | null>(null);
  const currentBeat = ref(0);

  // Local undo/redo stack for Channel Rack mutations
  const pastSnapshots = ref<DawHistorySnapshot[]>([]);
  const futureSnapshots = ref<DawHistorySnapshot[]>([]);

  const activePattern = computed<Pattern | null>(() => {
    if (patterns.value.length === 0) return null;
    return patterns.value.find((p) => p.id === activePatternId.value) ?? patterns.value[0];
  });

  const selectedChannel = computed<Channel | null>(() => {
    if (channels.value.length === 0) return null;
    return channels.value.find((c) => c.id === selectedChannelId.value) ?? channels.value[0];
  });

  const canUndoDaw = computed(() => pastSnapshots.value.length > 0);
  const canRedoDaw = computed(() => futureSnapshots.value.length > 0);

  function captureSnapshot(): DawHistorySnapshot {
    return deepClone({
      channels: channels.value,
      patterns: patterns.value,
      activePatternId: activePatternId.value,
      selectedChannelId: selectedChannelId.value,
    });
  }

  function recordUndoCheckpoint(): void {
    pastSnapshots.value.push(captureSnapshot());
    if (pastSnapshots.value.length > 40) {
      pastSnapshots.value.shift();
    }
    futureSnapshots.value = [];
  }

  function markDirtyAndSync(): void {
    dirty.value = true;
    const timeline = useTimelineStore();
    timeline.dirty = true;
    dawAudioEngine.syncChannels(channels.value);
    if (isPlayingPattern.value && activePattern.value && timeline.project) {
      dawAudioEngine.updateLivePattern(
        activePattern.value,
        channels.value,
        timeline.project.bpm,
        timeline.project.swing ?? 0,
      );
    }
  }

  function undoDaw(): boolean {
    const prev = pastSnapshots.value.pop();
    if (!prev) return false;
    futureSnapshots.value.push(captureSnapshot());
    channels.value = prev.channels;
    patterns.value = prev.patterns;
    activePatternId.value = prev.activePatternId;
    selectedChannelId.value = prev.selectedChannelId;
    markDirtyAndSync();
    return true;
  }

  function redoDaw(): boolean {
    const next = futureSnapshots.value.pop();
    if (!next) return false;
    pastSnapshots.value.push(captureSnapshot());
    channels.value = next.channels;
    patterns.value = next.patterns;
    activePatternId.value = next.activePatternId;
    selectedChannelId.value = next.selectedChannelId;
    markDirtyAndSync();
    return true;
  }

  function seedDefaultRack(pid: string): void {
    const kickId = createUuid();
    const snareId = createUuid();
    const clapId = createUuid();
    const hatId = createUuid();
    const synthId = createUuid();

    channels.value = [
      {
        id: kickId,
        project_id: pid,
        name: "Kick Punch",
        kind: "sampler",
        color: "#f97316",
        instrument_json: { sampleUrl: "/samples/kick-punch.wav", rootNote: 60 },
        asset_id: null,
        volume: 0.92,
        pan: 0,
        muted: false,
        solo: false,
        mixer_insert_index: 1,
        order: 0,
      },
      {
        id: snareId,
        project_id: pid,
        name: "Snare Crisp",
        kind: "sampler",
        color: "#2dd4bf",
        instrument_json: { sampleUrl: "/samples/snare-crisp.wav", rootNote: 60 },
        asset_id: null,
        volume: 0.85,
        pan: 0,
        muted: false,
        solo: false,
        mixer_insert_index: 2,
        order: 1,
      },
      {
        id: clapId,
        project_id: pid,
        name: "Clap Tight",
        kind: "sampler",
        color: "#fb7185",
        instrument_json: { sampleUrl: "/samples/clap-tight.wav", rootNote: 60 },
        asset_id: null,
        volume: 0.8,
        pan: 0.08,
        muted: false,
        solo: false,
        mixer_insert_index: 3,
        order: 2,
      },
      {
        id: hatId,
        project_id: pid,
        name: "Closed Hat",
        kind: "sampler",
        color: "#facc15",
        instrument_json: { sampleUrl: "/samples/hat-closed.wav", rootNote: 60 },
        asset_id: null,
        volume: 0.72,
        pan: -0.1,
        muted: false,
        solo: false,
        mixer_insert_index: 4,
        order: 3,
      },
      {
        id: synthId,
        project_id: pid,
        name: "Lead Synth",
        kind: "synth",
        color: "#38bdf8",
        instrument_json: { waveform: "sawtooth", rootNote: 60 },
        asset_id: null,
        volume: 0.7,
        pan: 0,
        muted: false,
        solo: false,
        mixer_insert_index: 5,
        order: 4,
      },
    ];

    const patId = createUuid();
    const channelData: Record<string, PatternChannelData> = {};
    for (const ch of channels.value) {
      channelData[ch.id] = { steps: createEmptySteps(16), notes: [] };
    }
    patterns.value = [
      {
        id: patId,
        project_id: pid,
        name: "Pattern 1",
        color: "#2dd4bf",
        length_beats: 4,
        step_count: 16,
        swing: 0,
        channel_data: channelData,
        order: 0,
      },
    ];
    activePatternId.value = patId;
    selectedChannelId.value = kickId;
  }

  function ensureChannelStepsInPattern(pattern: Pattern, channelId: string): PatternChannelData {
    let data = pattern.channel_data[channelId];
    if (!data) {
      data = { steps: createEmptySteps(pattern.step_count), notes: [] };
      pattern.channel_data[channelId] = data;
    } else if (data.steps.length !== pattern.step_count) {
      data.steps = resizeSteps(data.steps, pattern.step_count);
    }
    return data;
  }

  async function loadStarterManifest(): Promise<void> {
    if (typeof window === "undefined" || typeof fetch === "undefined") return;
    try {
      const resp = await fetch("/samples/manifest.json");
      if (!resp.ok) return;
      const data = (await resp.json()) as { samples?: StarterSample[] };
      if (Array.isArray(data.samples) && data.samples.length > 0) {
        starterSamples.value = data.samples;
      }
    } catch {
      // Keep built-in fallback manifest
    }
  }

  async function refreshAssets(pid?: string): Promise<void> {
    const auth = useAuthStore();
    if (!auth.accessToken) return;
    try {
      assets.value = await listAssets(auth.accessToken, pid ?? projectId.value ?? undefined);
    } catch {
      // Non-fatal; assets remain empty
    }
  }

  async function loadProjectDaw(pid: string): Promise<void> {
    const auth = useAuthStore();
    if (!auth.accessToken) return;

    stopPatternPlayback();
    loading.value = true;
    error.value = null;
    projectId.value = pid;
    pastSnapshots.value = [];
    futureSnapshots.value = [];

    try {
      const [data] = await Promise.all([
        getDawProject(auth.accessToken, pid),
        loadStarterManifest(),
        refreshAssets(pid),
      ]);

      if (data.channels.length === 0 && data.patterns.length === 0) {
        seedDefaultRack(pid);
        dirty.value = false;
      } else {
        channels.value = data.channels;
        patterns.value = data.patterns;
        if (patterns.value.length === 0) {
          const fallbackPatId = createUuid();
          const chData: Record<string, PatternChannelData> = {};
          for (const ch of channels.value) {
            chData[ch.id] = { steps: createEmptySteps(16), notes: [] };
          }
          patterns.value = [
            {
              id: fallbackPatId,
              project_id: pid,
              name: "Pattern 1",
              color: "#2dd4bf",
              length_beats: 4,
              step_count: 16,
              swing: 0,
              channel_data: chData,
              order: 0,
            },
          ];
        }
        for (const pat of patterns.value) {
          for (const ch of channels.value) {
            ensureChannelStepsInPattern(pat, ch.id);
          }
        }
        activePatternId.value = patterns.value[0]?.id ?? null;
        selectedChannelId.value = channels.value[0]?.id ?? null;
        dirty.value = false;
      }

      dawAudioEngine.syncChannels(channels.value);
    } catch (err) {
      error.value = err instanceof Error ? err.message : "Failed to load Channel Rack.";
    } finally {
      loading.value = false;
    }
  }

  async function saveProjectDaw(): Promise<void> {
    const auth = useAuthStore();
    const timeline = useTimelineStore();
    const workspace = useWorkspaceStore();
    if (!auth.accessToken || !projectId.value) return;

    saving.value = true;
    error.value = null;
    try {
      const saved = await saveDawProject(auth.accessToken, projectId.value, {
        title: timeline.project?.title,
        bpm: timeline.project?.bpm,
        key: timeline.project?.key,
        time_signature: timeline.project?.time_signature,
        workspace_json: workspace.serialize() as unknown as Record<string, unknown>,
        swing: timeline.project?.swing ?? activePattern.value?.swing ?? 0,
        playback_mode: timeline.playbackMode,
        channels: channels.value.map((ch, idx) => ({
          id: ch.id,
          name: ch.name,
          kind: ch.kind,
          color: ch.color,
          instrument_json: ch.instrument_json,
          asset_id: ch.asset_id,
          volume: ch.volume,
          pan: ch.pan,
          muted: ch.muted,
          solo: ch.solo,
          mixer_insert_index: ch.mixer_insert_index,
          order: idx,
        })),
        patterns: patterns.value.map((pat, idx) => ({
          id: pat.id,
          name: pat.name,
          color: pat.color,
          length_beats: pat.length_beats,
          step_count: pat.step_count,
          swing: pat.swing,
          channel_data: pat.channel_data,
          order: idx,
        })),
      });

      channels.value = saved.channels;
      patterns.value = saved.patterns;
      if (!patterns.value.some((p) => p.id === activePatternId.value)) {
        activePatternId.value = patterns.value[0]?.id ?? null;
      }
      if (!channels.value.some((c) => c.id === selectedChannelId.value)) {
        selectedChannelId.value = channels.value[0]?.id ?? null;
      }
      dirty.value = false;
    } catch (err) {
      error.value = err instanceof Error ? err.message : "Failed to save Channel Rack.";
    } finally {
      saving.value = false;
    }
  }

  function addChannel(
    kind: ChannelKind,
    options: {
      name?: string;
      instrument_json?: Record<string, unknown>;
      asset_id?: string | null;
      color?: string;
    } = {},
  ): Channel | null {
    if (!projectId.value) return null;
    recordUndoCheckpoint();
    const order = channels.value.length;
    const defaultNames: Record<ChannelKind, string> = {
      sampler: `Sampler ${order + 1}`,
      drum_kit: `Drum ${order + 1}`,
      synth: `Synth ${order + 1}`,
      fm_synth: `FM Synth ${order + 1}`,
    };
    const defaultInstrument: Record<ChannelKind, Record<string, unknown>> = {
      sampler: { sampleUrl: "/samples/kick-punch.wav", rootNote: 60 },
      drum_kit: { sampleUrl: "/samples/snare-crisp.wav", rootNote: 60 },
      synth: { waveform: "sawtooth", rootNote: 60 },
      fm_synth: { waveform: "sine", harmonicity: 2.5, modulationIndex: 6, rootNote: 48 },
    };

    const channel: Channel = {
      id: createUuid(),
      project_id: projectId.value,
      name: options.name ?? defaultNames[kind],
      kind,
      color: options.color ?? CHANNEL_PALETTE[order % CHANNEL_PALETTE.length],
      instrument_json: options.instrument_json ?? defaultInstrument[kind],
      asset_id: options.asset_id ?? null,
      volume: 0.85,
      pan: 0,
      muted: false,
      solo: false,
      mixer_insert_index: Math.min(16, order + 1),
      order,
    };

    channels.value.push(channel);
    for (const pat of patterns.value) {
      ensureChannelStepsInPattern(pat, channel.id);
    }
    selectedChannelId.value = channel.id;
    markDirtyAndSync();
    return channel;
  }

  function deleteChannel(channelId: string): void {
    recordUndoCheckpoint();
    channels.value = channels.value
      .filter((c) => c.id !== channelId)
      .map((c, idx) => ({ ...c, order: idx }));
    for (const pat of patterns.value) {
      delete pat.channel_data[channelId];
    }
    if (selectedChannelId.value === channelId) {
      selectedChannelId.value = channels.value[0]?.id ?? null;
    }
    markDirtyAndSync();
  }

  function updateChannel(
    channelId: string,
    patch: Partial<
      Pick<
        Channel,
        "name" | "volume" | "pan" | "muted" | "solo" | "mixer_insert_index" | "instrument_json"
      >
    >,
  ): void {
    const channel = channels.value.find((c) => c.id === channelId);
    if (!channel) return;
    recordUndoCheckpoint();
    if (patch.name !== undefined) channel.name = patch.name;
    if (patch.volume !== undefined) channel.volume = Math.max(0, Math.min(2, patch.volume));
    if (patch.pan !== undefined) channel.pan = Math.max(-1, Math.min(1, patch.pan));
    if (patch.muted !== undefined) channel.muted = patch.muted;
    if (patch.solo !== undefined) channel.solo = patch.solo;
    if (patch.mixer_insert_index !== undefined) {
      channel.mixer_insert_index = Math.max(0, Math.min(32, Math.round(patch.mixer_insert_index)));
    }
    if (patch.instrument_json !== undefined) {
      channel.instrument_json = { ...channel.instrument_json, ...patch.instrument_json };
    }
    markDirtyAndSync();
  }

  function applyStarterSample(sample: StarterSample, targetChannelId?: string): Channel | null {
    if (targetChannelId) {
      const target = channels.value.find((c) => c.id === targetChannelId);
      if (target) {
        recordUndoCheckpoint();
        target.name = sample.name;
        target.kind = "sampler";
        target.asset_id = null;
        target.instrument_json = {
          sampleUrl: sample.url,
          sampleId: sample.id,
          rootNote: sample.rootNote,
        };
        selectedChannelId.value = target.id;
        markDirtyAndSync();
        void dawAudioEngine.auditionChannel(target);
        return target;
      }
    }

    const created = addChannel("sampler", {
      name: sample.name,
      instrument_json: {
        sampleUrl: sample.url,
        sampleId: sample.id,
        rootNote: sample.rootNote,
      },
    });
    if (created) {
      void dawAudioEngine.auditionChannel(created);
    }
    return created;
  }

  function applyAssetSample(asset: AssetRecord, targetChannelId?: string): Channel | null {
    const label =
      asset.storage_path
        .split("/")
        .pop()
        ?.replace(/\.[^.]+$/, "") || "User Sample";
    const sampleUrl = asset.download_url ?? null;

    if (targetChannelId) {
      const target = channels.value.find((c) => c.id === targetChannelId);
      if (target) {
        recordUndoCheckpoint();
        target.name = label.slice(0, 120);
        target.kind = "sampler";
        target.asset_id = asset.id;
        target.instrument_json = {
          sampleUrl,
          storagePath: asset.storage_path,
          rootNote: 60,
        };
        selectedChannelId.value = target.id;
        markDirtyAndSync();
        if (sampleUrl) void dawAudioEngine.auditionSampleUrl(sampleUrl);
        return target;
      }
    }

    const created = addChannel("sampler", {
      name: label.slice(0, 120),
      asset_id: asset.id,
      instrument_json: {
        sampleUrl,
        storagePath: asset.storage_path,
        rootNote: 60,
      },
    });
    if (created && sampleUrl) {
      void dawAudioEngine.auditionSampleUrl(sampleUrl);
    }
    return created;
  }

  function createPattern(name?: string): Pattern | null {
    if (!projectId.value) return null;
    recordUndoCheckpoint();
    const order = patterns.value.length;
    const patId = createUuid();
    const channelData: Record<string, PatternChannelData> = {};
    for (const ch of channels.value) {
      channelData[ch.id] = { steps: createEmptySteps(16), notes: [] };
    }
    const pattern: Pattern = {
      id: patId,
      project_id: projectId.value,
      name: name ?? `Pattern ${order + 1}`,
      color: PATTERN_PALETTE[order % PATTERN_PALETTE.length],
      length_beats: 4,
      step_count: 16,
      swing: 0,
      channel_data: channelData,
      order,
    };
    patterns.value.push(pattern);
    activePatternId.value = patId;
    markDirtyAndSync();
    return pattern;
  }

  function duplicatePattern(sourceId?: string): Pattern | null {
    const src =
      patterns.value.find((p) => p.id === (sourceId ?? activePatternId.value)) ??
      activePattern.value;
    if (!src) return null;
    recordUndoCheckpoint();
    const order = patterns.value.length;
    const copy: Pattern = {
      ...deepClone(src),
      id: createUuid(),
      name: `${src.name} (Copy)`.slice(0, 120),
      color: PATTERN_PALETTE[order % PATTERN_PALETTE.length],
      order,
    };
    patterns.value.push(copy);
    activePatternId.value = copy.id;
    markDirtyAndSync();
    return copy;
  }

  function renamePattern(patternId: string, name: string): void {
    const pattern = patterns.value.find((p) => p.id === patternId);
    const cleaned = name.trim();
    if (!pattern || !cleaned) return;
    recordUndoCheckpoint();
    pattern.name = cleaned.slice(0, 120);
    markDirtyAndSync();
  }

  function selectPattern(patternId: string): void {
    if (!patterns.value.some((p) => p.id === patternId)) return;
    activePatternId.value = patternId;
    const timeline = useTimelineStore();
    if (isPlayingPattern.value && activePattern.value && timeline.project) {
      dawAudioEngine.updateLivePattern(
        activePattern.value,
        channels.value,
        timeline.project.bpm,
        timeline.project.swing ?? 0,
      );
    }
  }

  function setPatternStepCount(stepCount: 16 | 32 | 64): void {
    const pat = activePattern.value;
    if (!pat || pat.step_count === stepCount) return;
    recordUndoCheckpoint();
    pat.step_count = stepCount;
    pat.length_beats = stepCountToBeats(stepCount);
    for (const ch of channels.value) {
      const data = ensureChannelStepsInPattern(pat, ch.id);
      data.steps = resizeSteps(data.steps, stepCount);
    }
    markDirtyAndSync();
  }

  function setPatternSwing(swing: number): void {
    const pat = activePattern.value;
    if (!pat) return;
    const clamped = Math.max(0, Math.min(1, Number(swing.toFixed(2))));
    if (pat.swing === clamped) return;
    pat.swing = clamped;
    const timeline = useTimelineStore();
    if (timeline.project) {
      timeline.project.swing = clamped;
    }
    markDirtyAndSync();
  }

  function getStepsForChannel(channelId: string): PatternStep[] {
    const pat = activePattern.value;
    if (!pat) return [];
    return ensureChannelStepsInPattern(pat, channelId).steps;
  }

  function setStepActive(channelId: string, stepIndex: number, active: boolean): void {
    const pat = activePattern.value;
    if (!pat || stepIndex < 0 || stepIndex >= pat.step_count) return;
    const data = ensureChannelStepsInPattern(pat, channelId);
    const step = data.steps[stepIndex];
    if (!step || step.active === active) return;
    recordUndoCheckpoint();
    step.active = active;
    markDirtyAndSync();
  }

  function toggleStep(channelId: string, stepIndex: number): void {
    const pat = activePattern.value;
    if (!pat || stepIndex < 0 || stepIndex >= pat.step_count) return;
    const data = ensureChannelStepsInPattern(pat, channelId);
    const step = data.steps[stepIndex];
    if (!step) return;
    setStepActive(channelId, stepIndex, !step.active);
  }

  function setStepVelocity(channelId: string, stepIndex: number, velocity: number): void {
    const pat = activePattern.value;
    if (!pat || stepIndex < 0 || stepIndex >= pat.step_count) return;
    const data = ensureChannelStepsInPattern(pat, channelId);
    const step = data.steps[stepIndex];
    if (!step) return;
    const clamped = Math.max(0.05, Math.min(1, Number(velocity.toFixed(2))));
    if (step.velocity === clamped) return;
    step.velocity = clamped;
    if (!step.active) {
      step.active = true;
    }
    markDirtyAndSync();
  }

  function setStepPitchOffset(channelId: string, stepIndex: number, pitchOffset: number): void {
    const pat = activePattern.value;
    if (!pat || stepIndex < 0 || stepIndex >= pat.step_count) return;
    const data = ensureChannelStepsInPattern(pat, channelId);
    const step = data.steps[stepIndex];
    if (!step) return;
    const clamped = Math.max(-24, Math.min(24, Math.round(pitchOffset)));
    if (step.pitch_offset === clamped) return;
    step.pitch_offset = clamped;
    markDirtyAndSync();
  }

  function fillChannelSteps(channelId: string, interval: 2 | 4 | 8): void {
    const pat = activePattern.value;
    if (!pat) return;
    recordUndoCheckpoint();
    const data = ensureChannelStepsInPattern(pat, channelId);
    data.steps = buildStepFill(pat.step_count, interval);
    markDirtyAndSync();
  }

  function clearChannelSteps(channelId: string): void {
    const pat = activePattern.value;
    if (!pat) return;
    recordUndoCheckpoint();
    const data = ensureChannelStepsInPattern(pat, channelId);
    data.steps = createEmptySteps(pat.step_count);
    markDirtyAndSync();
  }

  async function playActivePattern(): Promise<void> {
    const pat = activePattern.value;
    const timeline = useTimelineStore();
    if (!pat || !timeline.project) return;
    if (timeline.isPlaying) {
      timeline.stopPlayback();
    }
    dawAudioEngine.setMetronome(timeline.metronomeEnabled);
    isPlayingPattern.value = true;
    await dawAudioEngine.playPattern(
      pat,
      channels.value,
      timeline.project.bpm,
      timeline.project.swing ?? 0,
      {
        onTick: (beat, stepIndex) => {
          currentBeat.value = beat;
          currentStep.value = stepIndex;
          timeline.playheadBeat = beat;
        },
        onStop: () => {
          isPlayingPattern.value = false;
          currentStep.value = null;
          currentBeat.value = 0;
        },
      },
    );
  }

  function stopPatternPlayback(): void {
    dawAudioEngine.stopPattern(false);
    isPlayingPattern.value = false;
    currentStep.value = null;
    currentBeat.value = 0;
  }

  async function togglePatternPlayback(): Promise<void> {
    if (isPlayingPattern.value) {
      stopPatternPlayback();
    } else {
      await playActivePattern();
    }
  }

  function auditionChannel(channelId: string): void {
    const ch = channels.value.find((c) => c.id === channelId);
    if (!ch) return;
    void dawAudioEngine.auditionChannel(ch);
  }

  function auditionSample(url: string): void {
    void dawAudioEngine.auditionSampleUrl(url);
  }

  function reset(): void {
    stopPatternPlayback();
    projectId.value = null;
    channels.value = [];
    patterns.value = [];
    activePatternId.value = null;
    selectedChannelId.value = null;
    assets.value = [];
    pastSnapshots.value = [];
    futureSnapshots.value = [];
    dirty.value = false;
    error.value = null;
  }

  return {
    projectId,
    channels,
    patterns,
    activePatternId,
    selectedChannelId,
    activePattern,
    selectedChannel,
    starterSamples,
    assets,
    loading,
    saving,
    dirty,
    error,
    isPlayingPattern,
    currentStep,
    currentBeat,
    canUndoDaw,
    canRedoDaw,
    loadProjectDaw,
    saveProjectDaw,
    refreshAssets,
    addChannel,
    deleteChannel,
    updateChannel,
    applyStarterSample,
    applyAssetSample,
    createPattern,
    duplicatePattern,
    renamePattern,
    selectPattern,
    setPatternStepCount,
    setPatternSwing,
    getStepsForChannel,
    toggleStep,
    setStepActive,
    setStepVelocity,
    setStepPitchOffset,
    fillChannelSteps,
    clearChannelSteps,
    playActivePattern,
    stopPatternPlayback,
    togglePatternPlayback,
    auditionChannel,
    auditionSample,
    undoDaw,
    redoDaw,
    reset,
  };
});

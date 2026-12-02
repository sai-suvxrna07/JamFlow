export type PlaybackMode = "pat" | "song";

export interface Project {
  id: string;
  owner_id: string;
  title: string;
  bpm: number;
  key: string;
  time_signature: string;
  workspace_json?: Record<string, unknown> | null;
  swing?: number;
  playback_mode?: PlaybackMode;
  created_at: string;
  updated_at: string;
}

export interface ProjectCreateInput {
  title: string;
  bpm: number;
  key: string;
  time_signature: string;
}

export interface ProjectUpdateInput {
  title?: string;
  bpm?: number;
  key?: string;
  time_signature?: string;
  workspace_json?: Record<string, unknown> | null;
  swing?: number;
  playback_mode?: PlaybackMode;
}

export interface MidiNote {
  pitch: number;
  start: number;
  duration: number;
  velocity: number;
}

export interface Clip {
  id: string;
  track_id: string;
  name: string;
  start_beat: number;
  length_beats: number;
  midi_json: MidiNote[] | null;
  storage_path: string | null;
  created_at?: string;
  updated_at?: string;
}

export interface Track {
  id: string;
  project_id: string;
  kind: "midi" | "audio";
  name: string;
  gain: number;
  muted: boolean;
  solo: boolean;
  order: number;
  clips: Clip[];
  created_at?: string;
  updated_at?: string;
}

export interface TimelineResponse {
  project: Project;
  tracks: Track[];
}

export interface TimelineSaveInput {
  title?: string;
  bpm?: number;
  key?: string;
  time_signature?: string;
  workspace_json?: Record<string, unknown> | null;
  swing?: number;
  playback_mode?: PlaybackMode;
  tracks: Array<{
    id?: string;
    kind: "midi" | "audio";
    name: string;
    gain: number;
    muted: boolean;
    solo: boolean;
    order: number;
    clips: Array<{
      id?: string;
      name: string;
      start_beat: number;
      length_beats: number;
      midi_json: MidiNote[] | null;
      storage_path: string | null;
    }>;
  }>;
}

export class ApiError extends Error {
  readonly status: number;

  constructor(status: number, message: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

const DEFAULT_API_URL = "http://localhost:8000";

export function getApiBaseUrl(): string {
  return (import.meta.env.VITE_API_URL || DEFAULT_API_URL).replace(/\/+$/, "");
}

export async function apiRequest<T>(
  path: string,
  accessToken: string,
  options: RequestInit = {},
): Promise<T> {
  const headers = new Headers(options.headers);
  headers.set("Authorization", `Bearer ${accessToken}`);
  if (options.body && !(options.body instanceof FormData) && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }

  const response = await fetch(`${getApiBaseUrl()}${path}`, {
    ...options,
    headers,
  });

  if (!response.ok) {
    let detail = `HTTP ${response.status}`;
    try {
      const data = (await response.json()) as { detail?: unknown };
      if (typeof data.detail === "string") {
        detail = data.detail;
      }
    } catch {
      // Keep status fallback when response is not JSON.
    }
    throw new ApiError(response.status, detail);
  }

  if (response.status === 204) {
    return undefined as T;
  }
  return (await response.json()) as T;
}

export function listProjects(accessToken: string): Promise<Project[]> {
  return apiRequest<Project[]>("/api/projects", accessToken);
}

export function createProject(accessToken: string, payload: ProjectCreateInput): Promise<Project> {
  return apiRequest<Project>("/api/projects", accessToken, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function updateProject(
  accessToken: string,
  projectId: string,
  payload: ProjectUpdateInput,
): Promise<Project> {
  return apiRequest<Project>(`/api/projects/${encodeURIComponent(projectId)}`, accessToken, {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
}

export function deleteProject(accessToken: string, projectId: string): Promise<void> {
  return apiRequest<void>(`/api/projects/${encodeURIComponent(projectId)}`, accessToken, {
    method: "DELETE",
  });
}

export function getTimeline(accessToken: string, projectId: string): Promise<TimelineResponse> {
  return apiRequest<TimelineResponse>(
    `/api/projects/${encodeURIComponent(projectId)}/timeline`,
    accessToken,
  );
}

export function saveTimeline(
  accessToken: string,
  projectId: string,
  payload: TimelineSaveInput,
): Promise<TimelineResponse> {
  return apiRequest<TimelineResponse>(
    `/api/projects/${encodeURIComponent(projectId)}/timeline`,
    accessToken,
    {
      method: "PUT",
      body: JSON.stringify(payload),
    },
  );
}

export interface QuotaInfo {
  date: string;
  used: number;
  limit: number;
  remaining: number;
}

export interface MelodyGenerateInput {
  prompt: string;
  key: string;
  bpm: number;
  bars: number;
  time_signature: string;
}

export interface MelodyGenerateResponse {
  notes: MidiNote[];
  midi_base64: string;
  provider: string;
  attempts: number;
  warnings: string[];
  quota: QuotaInfo;
}

export interface ChordItem {
  roman: string;
  symbol: string;
  pitch_classes: string[];
  midi_notes: number[];
  start_beat: number;
  duration_beats: number;
}

export interface ChordSuggestInput {
  key: string;
  mood: string;
  bars: number;
  vary_with_llm: boolean;
}

export interface ChordSuggestResponse {
  key: string;
  mood: string;
  chords: ChordItem[];
  explanation: string;
  variation_chords: ChordItem[] | null;
  variation_explanation: string | null;
  provider: string;
  llm_used: boolean;
  quota: QuotaInfo | null;
}

export function getAiQuota(accessToken: string): Promise<QuotaInfo> {
  return apiRequest<QuotaInfo>("/api/ai/quota", accessToken);
}

export function generateMelody(
  accessToken: string,
  payload: MelodyGenerateInput,
): Promise<MelodyGenerateResponse> {
  return apiRequest<MelodyGenerateResponse>("/api/ai/melody", accessToken, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function suggestChords(
  accessToken: string,
  payload: ChordSuggestInput,
): Promise<ChordSuggestResponse> {
  return apiRequest<ChordSuggestResponse>("/api/ai/chords", accessToken, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export interface AssetRecord {
  id: string;
  owner_id: string;
  project_id: string | null;
  storage_path: string;
  type: string;
  size_bytes: number;
  duration_s: number;
  source: "upload" | "generated" | "stem";
  created_at: string;
  download_url: string | null;
}

export interface StemOutputItem {
  name: string;
  asset_id: string;
  storage_path: string;
  duration_s: number;
  download_url: string;
}

export interface JobRecord {
  id: string;
  owner_id: string;
  project_id: string | null;
  type: "stem_separation" | "text_to_audio";
  status: "queued" | "running" | "succeeded" | "failed";
  input: Record<string, unknown>;
  output: { stems?: StemOutputItem[]; [key: string]: unknown } | null;
  error: string | null;
  provider: string | null;
  cost_estimate: number | null;
  latency_ms: number | null;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
}

export function uploadAudioAsset(
  accessToken: string,
  file: File,
  projectId?: string,
): Promise<AssetRecord> {
  const form = new FormData();
  form.append("file", file);
  if (projectId) {
    form.append("project_id", projectId);
  }
  return apiRequest<AssetRecord>("/api/assets/upload", accessToken, {
    method: "POST",
    body: form,
  });
}

export function createStemJob(
  accessToken: string,
  assetId: string,
  projectId?: string,
): Promise<JobRecord> {
  return apiRequest<JobRecord>("/api/jobs/stems", accessToken, {
    method: "POST",
    body: JSON.stringify({ asset_id: assetId, project_id: projectId ?? null }),
  });
}

export function listJobs(accessToken: string, projectId?: string): Promise<JobRecord[]> {
  const qs = projectId ? `?project_id=${encodeURIComponent(projectId)}` : "";
  return apiRequest<JobRecord[]>(`/api/jobs${qs}`, accessToken);
}

export function listAssets(accessToken: string, projectId?: string): Promise<AssetRecord[]> {
  const qs = projectId ? `?project_id=${encodeURIComponent(projectId)}` : "";
  return apiRequest<AssetRecord[]>(`/api/assets${qs}`, accessToken);
}

export function retryJob(accessToken: string, jobId: string): Promise<JobRecord> {
  return apiRequest<JobRecord>(`/api/jobs/${encodeURIComponent(jobId)}/retry`, accessToken, {
    method: "POST",
  });
}

export type ChannelKind = "synth" | "fm_synth" | "drum_kit" | "sampler";

export interface PatternStep {
  active: boolean;
  velocity: number;
  pitch_offset: number;
}

export interface PatternChannelData {
  steps: PatternStep[];
  notes: MidiNote[];
}

export interface Channel {
  id: string;
  project_id: string;
  name: string;
  kind: ChannelKind;
  color: string;
  instrument_json: Record<string, unknown>;
  asset_id: string | null;
  volume: number;
  pan: number;
  muted: boolean;
  solo: boolean;
  mixer_insert_index: number;
  order: number;
  created_at?: string;
  updated_at?: string;
}

export interface Pattern {
  id: string;
  project_id: string;
  name: string;
  color: string;
  length_beats: number;
  step_count: 16 | 32 | 64;
  swing: number;
  channel_data: Record<string, PatternChannelData>;
  order: number;
  created_at?: string;
  updated_at?: string;
}

export type PlaylistItemKind = "pattern" | "audio" | "automation";

export interface PlaylistItem {
  id: string;
  lane_id: string;
  kind: PlaylistItemKind;
  name: string;
  color: string;
  start_beat: number;
  length_beats: number;
  offset_beats: number;
  pattern_id: string | null;
  asset_id: string | null;
  automation_clip_id: string | null;
  storage_path: string | null;
  created_at?: string;
  updated_at?: string;
}

export interface PlaylistLane {
  id: string;
  project_id: string;
  name: string;
  color: string;
  muted: boolean;
  solo: boolean;
  height_px: number;
  order: number;
  items: PlaylistItem[];
  created_at?: string;
  updated_at?: string;
}

export type MixerEffectType =
  "eq3" | "filter" | "compressor" | "limiter" | "reverb" | "delay" | "chorus" | "distortion";

export interface MixerEffectSlot {
  id: string;
  type: MixerEffectType;
  enabled: boolean;
  wet: number;
  params: Record<string, number | string>;
}

export interface MixerSendRoute {
  target_insert_index: number;
  amount: number;
  pre_fader: boolean;
}

export interface MixerInsert {
  id: string;
  project_id: string;
  insert_index: number;
  name: string;
  color: string;
  volume: number;
  pan: number;
  stereo_width: number;
  muted: boolean;
  solo: boolean;
  effects_json: MixerEffectSlot[];
  sends_json: MixerSendRoute[];
  created_at?: string;
  updated_at?: string;
}

export interface DawProjectResponse {
  project: Project;
  channels: Channel[];
  patterns: Pattern[];
  playlist_lanes: PlaylistLane[];
  mixer_inserts: MixerInsert[];
}

export interface DawSaveInput {
  title?: string;
  bpm?: number;
  key?: string;
  time_signature?: string;
  workspace_json?: Record<string, unknown> | null;
  swing?: number;
  playback_mode?: PlaybackMode;
  channels: Array<{
    id?: string;
    name: string;
    kind: ChannelKind;
    color: string;
    instrument_json: Record<string, unknown>;
    asset_id: string | null;
    volume: number;
    pan: number;
    muted: boolean;
    solo: boolean;
    mixer_insert_index: number;
    order: number;
  }>;
  patterns: Array<{
    id?: string;
    name: string;
    color: string;
    length_beats: number;
    step_count: 16 | 32 | 64;
    swing: number;
    channel_data: Record<string, PatternChannelData>;
    order: number;
  }>;
  playlist_lanes?: Array<{
    id?: string;
    name: string;
    color: string;
    muted: boolean;
    solo: boolean;
    height_px: number;
    order: number;
    items: Array<{
      id?: string;
      kind: PlaylistItemKind;
      name: string;
      color: string;
      start_beat: number;
      length_beats: number;
      offset_beats: number;
      pattern_id: string | null;
      asset_id: string | null;
      automation_clip_id: string | null;
      storage_path: string | null;
    }>;
  }>;
  mixer_inserts?: Array<{
    id?: string;
    insert_index: number;
    name: string;
    color: string;
    volume: number;
    pan: number;
    stereo_width: number;
    muted: boolean;
    solo: boolean;
    effects_json: MixerEffectSlot[];
    sends_json: MixerSendRoute[];
  }>;
}

export function getDawProject(accessToken: string, projectId: string): Promise<DawProjectResponse> {
  return apiRequest<DawProjectResponse>(
    `/api/projects/${encodeURIComponent(projectId)}/daw`,
    accessToken,
  );
}

export function saveDawProject(
  accessToken: string,
  projectId: string,
  payload: DawSaveInput,
): Promise<DawProjectResponse> {
  return apiRequest<DawProjectResponse>(
    `/api/projects/${encodeURIComponent(projectId)}/daw`,
    accessToken,
    {
      method: "PUT",
      body: JSON.stringify(payload),
    },
  );
}

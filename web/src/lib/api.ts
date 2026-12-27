export type PlaybackMode = "pat" | "song";

export interface Project {
  id: string;
  owner_id: string;
  title: string;
  bpm: number;
  key: string;
  time_signature: string;
  lyrics?: string | null;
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
  lyrics?: string | null;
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
  lyrics?: string | null;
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
const DEFAULT_REQUEST_TIMEOUT_MS = 45_000;
/** Beat / music-audio generation can poll Suno or wait on Lyria/ElevenLabs. */
const MUSIC_BEAT_REQUEST_TIMEOUT_MS = 120_000;

export function getApiBaseUrl(): string {
  const configured = import.meta.env.VITE_API_URL?.trim();
  if (configured) {
    return configured.replace(/\/+$/, "");
  }
  if (import.meta.env.PROD) {
    return "";
  }
  return DEFAULT_API_URL;
}

const VALIDATION_LOC_PREFIXES = new Set(["body", "query", "path", "header", "cookie"]);

export function formatApiErrorDetail(detail: unknown, status: number): string {
  if (typeof detail === "string") {
    const trimmed = detail.trim();
    return trimmed || `HTTP ${status}`;
  }
  if (Array.isArray(detail)) {
    const messages: string[] = [];
    for (const item of detail) {
      if (typeof item === "string") {
        const trimmed = item.trim();
        if (trimmed) messages.push(trimmed);
        continue;
      }
      if (!item || typeof item !== "object") continue;
      const entry = item as { loc?: unknown; msg?: unknown };
      const rawLoc = Array.isArray(entry.loc) ? entry.loc.map((seg) => String(seg)) : [];
      const fieldParts =
        rawLoc.length > 1 && VALIDATION_LOC_PREFIXES.has(rawLoc[0] ?? "")
          ? rawLoc.slice(1)
          : rawLoc;
      const field = fieldParts.join(".");
      const rawMsg = typeof entry.msg === "string" ? entry.msg.trim() : "";
      const cleanMsg = rawMsg.replace(/^Value error,\s*/i, "");
      if (field && cleanMsg) {
        messages.push(`${field}: ${cleanMsg}`);
      } else if (cleanMsg) {
        messages.push(cleanMsg);
      } else if (field) {
        messages.push(`Invalid ${field}`);
      }
    }
    if (messages.length > 0) {
      return messages.join("; ");
    }
  }
  return `HTTP ${status}`;
}

export type ApiRequestOptions = RequestInit & {
  /** Override the default client-side abort timeout (ms). */
  timeoutMs?: number;
};

export async function apiRequest<T>(
  path: string,
  accessToken: string,
  options: ApiRequestOptions = {},
): Promise<T> {
  const { timeoutMs, ...fetchOptions } = options;
  const headers = new Headers(fetchOptions.headers);
  if (accessToken && accessToken !== "cursor-session") {
    headers.set("Authorization", `Bearer ${accessToken}`);
  }
  if (
    fetchOptions.body &&
    !(fetchOptions.body instanceof FormData) &&
    !headers.has("Content-Type")
  ) {
    headers.set("Content-Type", "application/json");
  }

  const controller = new AbortController();
  let timedOut = false;
  const externalSignal = fetchOptions.signal;
  const onExternalAbort = () => controller.abort();
  if (externalSignal) {
    if (externalSignal.aborted) {
      controller.abort();
    } else {
      externalSignal.addEventListener("abort", onExternalAbort, { once: true });
    }
  }
  const effectiveTimeoutMs = timeoutMs ?? DEFAULT_REQUEST_TIMEOUT_MS;
  const timeoutId = globalThis.setTimeout(() => {
    timedOut = true;
    controller.abort();
  }, effectiveTimeoutMs);

  let response: Response;
  try {
    response = await fetch(`${getApiBaseUrl()}${path}`, {
      ...fetchOptions,
      headers,
      signal: controller.signal,
    });
  } catch (err) {
    if (timedOut) {
      throw new ApiError(0, "Request timed out while waiting for the server. Please try again.");
    }
    if (err instanceof DOMException && err.name === "AbortError") {
      throw new ApiError(0, "Request cancelled.");
    }
    if (
      err instanceof TypeError ||
      (err instanceof Error && /load failed|failed to fetch|networkerror/i.test(err.message))
    ) {
      throw new ApiError(
        0,
        "Could not reach the Musicly API server (network interruption or server timeout). Please try again.",
      );
    }
    throw err;
  } finally {
    globalThis.clearTimeout(timeoutId);
    externalSignal?.removeEventListener("abort", onExternalAbort);
  }

  if (!response.ok) {
    let detail = `HTTP ${response.status}`;
    try {
      const data = (await response.json()) as { detail?: unknown };
      detail = formatApiErrorDetail(data.detail, response.status);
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

export interface TokenUsage {
  prompt_tokens: number;
  completion_tokens: number;
  total_tokens: number;
}

export type AiProviderKey = "openai" | "openai_beat" | "gemini" | "lyria" | "elevenlabs" | "suno";

export interface AiProviderStatusItem {
  provider: AiProviderKey;
  configured: boolean;
  model: string;
  last_ok: boolean | null;
  last_latency_ms: number | null;
  last_error: string | null;
  last_checked_at: string | null;
}

export interface AiStatusResponse {
  llm_provider: string;
  music_provider?: string;
  openai_configured: boolean;
  gemini_configured: boolean;
  lyria_configured?: boolean;
  elevenlabs_configured?: boolean;
  suno_configured?: boolean;
  providers: AiProviderStatusItem[];
  last_beat_ok?: boolean | null;
  last_beat_error?: string | null;
  last_beat_model?: string | null;
  last_beat_model_requested?: string | null;
  last_beat_latency_ms?: number | null;
  last_beat_checked_at?: string | null;
}

export interface AiProviderTestItem {
  provider: AiProviderKey;
  configured: boolean;
  ok: boolean;
  model: string;
  latency_ms: number;
  error: string | null;
  http_status?: number | null;
  error_type?: string | null;
  error_code?: string | null;
  error_message?: string | null;
  hint?: string | null;
  failure_kind?: string | null;
  key_prefix?: string | null;
  key_length?: number | null;
  key_chars_removed?: number | null;
  key_well_formed?: boolean | null;
  model_requested?: string | null;
  model_used?: string | null;
  model_fallback_used?: boolean;
  models_list_ok?: boolean | null;
  timeout_stage?: string | null;
  timeout_budget_s?: number | null;
}

export interface AiProviderTestResponse {
  results: AiProviderTestItem[];
}

export interface MelodyGenerateResponse {
  notes: MidiNote[];
  midi_base64: string;
  provider: string;
  model?: string | null;
  used_fallback?: boolean;
  fallback_reason?: string | null;
  attempts: number;
  warnings: string[];
  usage?: TokenUsage | null;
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

export function getAiStatus(accessToken: string): Promise<AiStatusResponse> {
  return apiRequest<AiStatusResponse>("/api/ai/status", accessToken);
}

export function testAiProviders(
  accessToken: string,
  provider: AiProviderKey | "all" = "all",
): Promise<AiProviderTestResponse> {
  return apiRequest<AiProviderTestResponse>("/api/ai/test", accessToken, {
    method: "POST",
    body: JSON.stringify({ provider }),
  });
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
  source: "upload" | "generated" | "stem" | "render" | "vocal";
  metadata_json?: Record<string, unknown> | null;
  created_at: string;
  download_url: string | null;
}

export interface TranscribeAudioResponse {
  text: string;
  language: string | null;
  provider: string;
  model: string;
  duration_s: number | null;
  latency_ms: number;
  cost_estimate: number;
  available: boolean;
  quota: QuotaInfo | null;
  warnings: string[];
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
  options?: { durationS?: number; source?: "upload" | "vocal" },
): Promise<AssetRecord> {
  const form = new FormData();
  form.append("file", file);
  if (projectId) {
    form.append("project_id", projectId);
  }
  if (options?.durationS != null && Number.isFinite(options.durationS)) {
    form.append("duration_s", String(options.durationS));
  }
  if (options?.source) {
    form.append("source", options.source);
  }
  return apiRequest<AssetRecord>("/api/assets/upload", accessToken, {
    method: "POST",
    body: form,
  });
}

export function transcribeAudioAsset(
  accessToken: string,
  assetId: string,
  projectId?: string,
  language?: string,
): Promise<TranscribeAudioResponse> {
  return apiRequest<TranscribeAudioResponse>("/api/ai/transcribe", accessToken, {
    method: "POST",
    body: JSON.stringify({
      asset_id: assetId,
      project_id: projectId ?? null,
      language: language ?? null,
    }),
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
  | "eq3"
  | "filter"
  | "autofilter"
  | "compressor"
  | "limiter"
  | "reverb"
  | "delay"
  | "chorus"
  | "phaser"
  | "tremolo"
  | "distortion"
  | "bitcrusher"
  | "darktone";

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

export type AutomationTargetType = "mixer_insert" | "fx_slot" | "channel" | "master";
export type AutomationCurveType = "linear" | "smooth" | "hold";

export interface AutomationPoint {
  beat: number;
  value: number;
  curve: AutomationCurveType;
  tension?: number;
}

export interface AutomationClip {
  id: string;
  project_id: string;
  name: string;
  target_type: AutomationTargetType;
  target_id: string;
  param_path: string;
  min_val: number;
  max_val: number;
  color: string;
  points_json: AutomationPoint[];
  created_at?: string;
  updated_at?: string;
}

export interface DawProjectResponse {
  project: Project;
  channels: Channel[];
  patterns: Pattern[];
  playlist_lanes: PlaylistLane[];
  mixer_inserts: MixerInsert[];
  automation_clips?: AutomationClip[];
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
  automation_clips?: Array<{
    id?: string;
    name: string;
    target_type: AutomationTargetType;
    target_id: string;
    param_path: string;
    min_val: number;
    max_val: number;
    color: string;
    points_json: AutomationPoint[];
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

export type AiBeatGenre = "trap" | "lofi" | "house" | "boom_bap" | "pop" | "rnb" | "edm";
export type AiFillMode = "vertical" | "horizontal";
export type AiRole = "drums" | "bass" | "chords" | "lead" | "pad";

export const MAX_AI_PROMPT_CHARS = 4000;

export const BEAT_GENRE_OPTIONS: ReadonlyArray<{ id: AiBeatGenre; label: string }> = [
  { id: "trap", label: "Trap" },
  { id: "lofi", label: "Lo-Fi" },
  { id: "house", label: "House" },
  { id: "boom_bap", label: "Boom Bap" },
  { id: "pop", label: "Pop" },
  { id: "rnb", label: "R&B" },
  { id: "edm", label: "EDM" },
];

export const BEAT_SONG_LENGTH_OPTIONS: ReadonlyArray<{ value: number; label: string }> = [
  { value: 48, label: "Full Song · 48 bars (Default)" },
  { value: 32, label: "Compact Song · 32 bars" },
  { value: 64, label: "Extended Song · 64 bars" },
  { value: 4, label: "Single Loop · 4 bars" },
  { value: 2, label: "Short Loop · 2 bars (32 steps)" },
];

export function computeBeatMotifBars(songBars: number): number {
  return songBars <= 4 ? Math.max(1, Math.floor(songBars)) : 4;
}

export interface BarChordSummary {
  bar: number;
  symbol: string;
  root_pitch_class: number;
}

export interface AnalyzedContext {
  key: string;
  scale_pitch_classes: number[];
  bpm: number;
  time_signature: string;
  bar_start: number;
  bar_end: number;
  rhythmic_density: string;
  existing_roles: string[];
  bar_chords: BarChordSummary[];
  total_notes_analyzed: number;
  summary: string;
}

export interface AiGeneratedPart {
  role: AiRole;
  name: string;
  kind: ChannelKind;
  color: string;
  instrument_json: Record<string, unknown>;
  mixer_insert_index: number;
  volume?: number;
  pan?: number;
  effects?: MixerEffectSlot[];
  sends?: Array<{ target_insert_index: number; amount: number; pre_fader?: boolean }>;
  steps: PatternStep[];
  notes: MidiNote[];
}

export interface AiSectionPartData {
  part_index: number;
  part_name: string;
  role: AiRole;
  steps: PatternStep[];
  notes: MidiNote[];
}

export interface AiArrangementSection {
  name: string;
  section_kind: string;
  bar_start: number;
  bars: number;
  pattern_bars: number;
  step_count: 16 | 32 | 64;
  length_beats: number;
  swing: number;
  variation: string;
  active_roles: string[];
  parts_data: AiSectionPartData[];
}

export interface AiGeneratedAudio {
  audio_base64: string;
  mime_type: string;
  sample_rate_hz: number;
  channels: number;
  duration_s: number;
  provider: string;
  model: string;
  structure_notes?: string | null;
  external_song_id?: string | null;
}

export interface BeatGenerateInput {
  project_id?: string | null;
  prompt: string;
  genre?: AiBeatGenre;
  key?: string;
  bpm?: number;
  bars?: number;
  song_bars?: number;
  auto_style_tempo_key?: boolean;
  time_signature?: string;
  include_bass?: boolean;
  include_melody?: boolean;
  scale_lock?: boolean;
  generate_audio?: boolean;
  lyrics?: string | null;
  instrumental?: boolean;
}

export interface BeatGenerateResponse {
  pattern_name: string;
  step_count: 16 | 32 | 64;
  length_beats: number;
  swing: number;
  parts: AiGeneratedPart[];
  arrangement_sections?: AiArrangementSection[];
  total_bars?: number;
  suggested_bpm?: number | null;
  suggested_key?: string | null;
  style_profile?: string | null;
  generated_audio?: AiGeneratedAudio | null;
  provider: string;
  model?: string | null;
  used_fallback?: boolean;
  fallback_reason?: string | null;
  attempts: number;
  latency_ms: number;
  cost_estimate: number;
  usage?: TokenUsage | null;
  warnings?: string[];
  quota: QuotaInfo;
}

export interface FillGenerateInput {
  project_id?: string | null;
  prompt: string;
  genre?: AiBeatGenre;
  key?: string;
  bpm?: number;
  time_signature?: string;
  fill_mode?: AiFillMode;
  bar_start?: number;
  bar_end?: number;
  target_roles?: AiRole[];
  scale_lock?: boolean;
  channels?: Array<Record<string, unknown>>;
  patterns?: Array<Record<string, unknown>>;
  playlist_lanes?: Array<Record<string, unknown>>;
}

export interface FillGenerateResponse {
  pattern_name: string;
  step_count: 16 | 32 | 64;
  length_beats: number;
  swing: number;
  bar_start: number;
  bar_end: number;
  fill_mode: AiFillMode;
  parts: AiGeneratedPart[];
  context: AnalyzedContext;
  provider: string;
  model?: string | null;
  used_fallback?: boolean;
  fallback_reason?: string | null;
  attempts: number;
  latency_ms: number;
  cost_estimate: number;
  usage?: TokenUsage | null;
  warnings?: string[];
  quota: QuotaInfo;
}

export function generateBeat(
  accessToken: string,
  payload: BeatGenerateInput,
  options: Pick<ApiRequestOptions, "signal" | "timeoutMs"> = {},
): Promise<BeatGenerateResponse> {
  return apiRequest<BeatGenerateResponse>("/api/ai/beat", accessToken, {
    method: "POST",
    body: JSON.stringify(payload),
    timeoutMs: options.timeoutMs ?? MUSIC_BEAT_REQUEST_TIMEOUT_MS,
    signal: options.signal,
  });
}

export function generateContextFill(
  accessToken: string,
  payload: FillGenerateInput,
): Promise<FillGenerateResponse> {
  return apiRequest<FillGenerateResponse>("/api/ai/fill", accessToken, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export interface StarterTrack {
  id: string;
  title: string;
  bpm: number;
  key: string;
  time_signature: string;
  blurb: string;
}

export function listStarterTracks(): Promise<StarterTrack[]> {
  return fetch(`${getApiBaseUrl()}/api/studio/starters`).then(async (response) => {
    if (!response.ok) {
      throw new ApiError(response.status, "Could not load starter tracks.");
    }
    return (await response.json()) as StarterTrack[];
  });
}

export function seedStarterProjects(accessToken: string): Promise<Project[]> {
  return apiRequest<Project[]>("/api/studio/seed", accessToken, { method: "POST" });
}

export function createStarterProject(accessToken: string, presetId: string): Promise<Project> {
  return apiRequest<Project>(`/api/studio/starters/${encodeURIComponent(presetId)}`, accessToken, {
    method: "POST",
  });
}

export function exportMusicXml(
  accessToken: string,
  payload: {
    title: string;
    bpm: number;
    key: string;
    time_signature: string;
    notes: MidiNote[];
  },
): Promise<{ filename: string; musicxml: string; provider: string }> {
  return apiRequest("/api/studio/export/musicxml", accessToken, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function createAudioToMidiJob(
  accessToken: string,
  payload: { asset_id: string; project_id?: string | null; bpm?: number },
): Promise<JobRecord> {
  return apiRequest<JobRecord>("/api/jobs/audio-to-midi", accessToken, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

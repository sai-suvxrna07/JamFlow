export interface Project {
  id: string;
  owner_id: string;
  title: string;
  bpm: number;
  key: string;
  time_signature: string;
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

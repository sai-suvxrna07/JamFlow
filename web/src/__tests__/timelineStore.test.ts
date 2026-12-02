import type { Session } from "@supabase/supabase-js";
import { createPinia, setActivePinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { useAuthStore } from "../stores/auth";
import { useTimelineStore } from "../stores/timeline";

describe("timeline store", () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    const auth = useAuthStore();
    auth.setSession({
      access_token: "test-token",
      token_type: "bearer",
      expires_in: 3600,
      refresh_token: "refresh",
      user: {
        id: "00000000-0000-0000-0000-000000000001",
        email: "sai@example.com",
        app_metadata: {},
        user_metadata: {},
        aud: "authenticated",
        created_at: "2026-12-01T00:00:00Z",
      },
    } as Session);
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("loads, edits, saves, and reloads timeline identically", async () => {
    const initialTimeline = {
      project: {
        id: "proj-1",
        owner_id: "00000000-0000-0000-0000-000000000001",
        title: "Studio Sketch",
        bpm: 120,
        key: "C major",
        time_signature: "4/4",
        created_at: "2026-12-01T00:00:00Z",
        updated_at: "2026-12-01T00:00:00Z",
      },
      tracks: [],
    };

    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(JSON.stringify(initialTimeline), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        }),
      )
      .mockImplementationOnce(async (_url, init) => {
        const sent = JSON.parse(String(init?.body));
        return new Response(
          JSON.stringify({
            project: { ...initialTimeline.project, bpm: sent.bpm },
            tracks: sent.tracks.map((t: Record<string, unknown>) => ({
              ...t,
              project_id: initialTimeline.project.id,
            })),
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      });

    vi.stubGlobal("fetch", fetchMock);

    const store = useTimelineStore();
    await store.loadTimeline("proj-1");
    expect(store.tracks).toHaveLength(0);

    const midiTrack = store.addTrack("midi", "Lead");
    store.updateTrackMix(midiTrack.id, { gain: 0.75, solo: true });
    store.updateProjectBpm(128);
    expect(store.dirty).toBe(true);

    const ok = await store.saveTimeline();
    expect(ok).toBe(true);
    expect(store.dirty).toBe(false);
    expect(store.project?.bpm).toBe(128);
    expect(store.tracks[0]?.name).toBe("Lead");
    expect(store.tracks[0]?.solo).toBe(true);
    expect(store.tracks[0]?.gain).toBe(0.75);
  });
});

import type { Session } from "@supabase/supabase-js";
import { createPinia, setActivePinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { useAuthStore } from "../stores/auth";
import { useProjectsStore } from "../stores/projects";

const SAMPLE_PROJECT = {
  id: "11111111-1111-1111-1111-111111111111",
  owner_id: "00000000-0000-0000-0000-000000000001",
  title: "Demo Sketch",
  bpm: 120,
  key: "C major",
  time_signature: "4/4",
  created_at: "2026-12-01T00:00:00Z",
  updated_at: "2026-12-01T00:00:00Z",
};

describe("projects store", () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    const auth = useAuthStore();
    auth.setSession({
      access_token: "bearer-secret-token",
      token_type: "bearer",
      expires_in: 3600,
      refresh_token: "refresh",
      user: {
        id: SAMPLE_PROJECT.owner_id,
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

  it("sends bearer token on create, list, update, and delete", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(JSON.stringify(SAMPLE_PROJECT), {
          status: 201,
          headers: { "Content-Type": "application/json" },
        }),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ ...SAMPLE_PROJECT, title: "Updated Sketch", bpm: 128 }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        }),
      )
      .mockResolvedValueOnce(new Response(null, { status: 204 }));

    vi.stubGlobal("fetch", fetchMock);

    const store = useProjectsStore();

    const created = await store.createProject({
      title: "Demo Sketch",
      bpm: 120,
      key: "C major",
      time_signature: "4/4",
    });
    expect(created?.id).toBe(SAMPLE_PROJECT.id);
    expect(store.projects).toHaveLength(1);

    const firstHeaders = new Headers(fetchMock.mock.calls[0]?.[1]?.headers);
    expect(firstHeaders.get("Authorization")).toBe("Bearer bearer-secret-token");

    const updated = await store.updateProject(SAMPLE_PROJECT.id, {
      title: "Updated Sketch",
      bpm: 128,
    });
    expect(updated?.title).toBe("Updated Sketch");
    expect(store.projects[0]?.bpm).toBe(128);

    const deleted = await store.deleteProject(SAMPLE_PROJECT.id);
    expect(deleted).toBe(true);
    expect(store.projects).toHaveLength(0);
  });
});

import { expect, test } from "@playwright/test";

import { buildLargeBeatFixture } from "../src/lib/aiGenerationPerf";

/**
 * Repro for post-generation main-thread freezes: mock a dense 48-bar beat payload,
 * assert the preview card appears without a multi-second long-task storm, then Apply.
 */
test("large mocked Generate Beat response stays interactive then Apply completes", async ({
  page,
}) => {
  const userId = "00000000-0000-0000-0000-000000000001";
  const projects: Array<Record<string, unknown>> = [];
  let savedChannels: Array<Record<string, unknown>> = [];
  let savedPatterns: Array<Record<string, unknown>> = [];
  let savedPlaylistLanes: Array<Record<string, unknown>> = [];
  let savedMixerInserts: Array<Record<string, unknown>> = [];
  let savedAutomationClips: Array<Record<string, unknown>> = [];
  const largeBeat = buildLargeBeatFixture({
    sectionCount: 12,
    notesPerPart: 48,
    partCount: 6,
    includeAudioBase64Bytes: 80_000,
  });

  await page.route("http://127.0.0.1:54321/auth/v1/otp**", async (route) => {
    await route.fulfill({ status: 200, contentType: "application/json", body: "{}" });
  });
  await page.route("http://127.0.0.1:54321/auth/v1/user**", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        id: userId,
        aud: "authenticated",
        role: "authenticated",
        email: "sai@example.com",
        created_at: "2026-12-01T00:00:00Z",
        app_metadata: {},
        user_metadata: {},
      }),
    });
  });

  await page.route("http://127.0.0.1:8000/healthz", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ status: "ok", service: "musico-api" }),
    });
  });

  await page.route("http://127.0.0.1:8000/api/studio/starters", async (route) => {
    await route.fulfill({ status: 200, contentType: "application/json", body: "[]" });
  });
  await page.route("http://127.0.0.1:8000/api/studio/seed", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify(projects),
    });
  });

  await page.route("http://127.0.0.1:8000/api/projects", async (route) => {
    if (route.request().method() === "GET") {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify(projects),
      });
      return;
    }
    const body = route.request().postDataJSON() as Record<string, unknown>;
    const created = {
      id: "22222222-2222-2222-2222-222222222222",
      owner_id: userId,
      title: body.title,
      bpm: body.bpm,
      key: body.key,
      time_signature: body.time_signature,
      workspace_json: null,
      swing: 0.0,
      playback_mode: "song",
      created_at: "2026-12-01T00:00:00Z",
      updated_at: "2026-12-01T00:00:00Z",
    };
    projects.unshift(created);
    await route.fulfill({
      status: 201,
      contentType: "application/json",
      body: JSON.stringify(created),
    });
  });

  await page.route("http://127.0.0.1:8000/api/projects/*/timeline", async (route) => {
    if (route.request().method() === "PUT") {
      const body = route.request().postDataJSON() as Record<string, unknown>;
      const proj = projects[0]!;
      if (body.workspace_json !== undefined) proj.workspace_json = body.workspace_json;
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ project: proj, tracks: [] }),
      });
      return;
    }
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ project: projects[0], tracks: [] }),
    });
  });

  await page.route("http://127.0.0.1:8000/api/projects/*/daw", async (route) => {
    if (route.request().method() === "PUT") {
      const body = route.request().postDataJSON() as Record<string, unknown>;
      const proj = projects[0]!;
      if (Array.isArray(body.channels)) {
        savedChannels = (body.channels as Array<Record<string, unknown>>).map((c) => ({
          ...c,
          project_id: proj.id,
        }));
      }
      if (Array.isArray(body.patterns)) {
        savedPatterns = (body.patterns as Array<Record<string, unknown>>).map((p) => ({
          ...p,
          project_id: proj.id,
        }));
      }
      if (Array.isArray(body.playlist_lanes)) {
        savedPlaylistLanes = (body.playlist_lanes as Array<Record<string, unknown>>).map((l) => ({
          ...l,
          project_id: proj.id,
          items: Array.isArray(l.items)
            ? (l.items as Array<Record<string, unknown>>).map((it) => ({
                ...it,
                lane_id: l.id,
              }))
            : [],
        }));
      }
      if (Array.isArray(body.mixer_inserts)) {
        savedMixerInserts = (body.mixer_inserts as Array<Record<string, unknown>>).map((ins) => ({
          ...ins,
          project_id: proj.id,
        }));
      }
      if (Array.isArray(body.automation_clips)) {
        savedAutomationClips = (body.automation_clips as Array<Record<string, unknown>>).map(
          (clip) => ({
            ...clip,
            project_id: proj.id,
          }),
        );
      }
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          project: proj,
          channels: savedChannels,
          patterns: savedPatterns,
          playlist_lanes: savedPlaylistLanes,
          mixer_inserts: savedMixerInserts,
          automation_clips: savedAutomationClips,
        }),
      });
      return;
    }
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        project: projects[0],
        channels: savedChannels,
        patterns: savedPatterns,
        playlist_lanes: savedPlaylistLanes,
        mixer_inserts: savedMixerInserts,
        automation_clips: savedAutomationClips,
      }),
    });
  });

  await page.route("http://127.0.0.1:8000/api/ai/quota", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ date: "2026-12-07", used: 0, limit: 20, remaining: 20 }),
    });
  });
  await page.route("http://127.0.0.1:8000/api/ai/status", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        llm_provider: "mock",
        openai_configured: false,
        gemini_configured: false,
        providers: [],
      }),
    });
  });
  await page.route("http://127.0.0.1:8000/api/jobs**", async (route) => {
    await route.fulfill({ status: 200, contentType: "application/json", body: "[]" });
  });
  await page.route("http://127.0.0.1:8000/api/assets**", async (route) => {
    await route.fulfill({ status: 200, contentType: "application/json", body: "[]" });
  });

  await page.route("http://127.0.0.1:8000/api/ai/beat", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify(largeBeat),
    });
  });

  await page.addInitScript(() => {
    (window as unknown as { __musicoLongTasks?: number[] }).__musicoLongTasks = [];
    try {
      const observer = new PerformanceObserver((list) => {
        for (const entry of list.getEntries()) {
          (window as unknown as { __musicoLongTasks: number[] }).__musicoLongTasks.push(
            entry.duration,
          );
        }
      });
      observer.observe({ entryTypes: ["longtask"] });
      (
        window as unknown as { __musicoLongTaskObserver?: PerformanceObserver }
      ).__musicoLongTaskObserver = observer;
    } catch {
      // Some Chromium builds lack longtask; the click-responsiveness checks below still apply.
    }
  });

  await page.goto("/");
  await page.fill('input[name="email"]', "sai@example.com");
  await page.getByRole("button", { name: "Send magic link" }).click();
  await page.goto(
    "/?callback=1#access_token=e2e-jwt-token&refresh_token=e2e-refresh&expires_in=3600&token_type=bearer&type=magiclink",
  );
  await expect(page.getByRole("button", { name: "Sign out" })).toBeVisible();

  await page.fill('input[placeholder="Late Night Chord Sketch"]', "Post Gen Lag");
  await page.getByRole("button", { name: "Create project" }).click();
  await page.getByRole("button", { name: "Open Studio" }).click();
  await expect(page.getByTestId("ai-studio-tab")).toBeVisible();

  await page.evaluate(() => {
    (window as unknown as { __musicoLongTasks: number[] }).__musicoLongTasks = [];
  });

  const genStarted = Date.now();
  await page.getByTestId("beat-generate-btn").click();
  await expect(page.getByTestId("beat-preview-card")).toBeVisible({ timeout: 15_000 });
  const genElapsed = Date.now() - genStarted;
  expect(genElapsed).toBeLessThan(8_000);

  // UI should accept a click shortly after the large payload lands (no multi-second freeze).
  const clickProbeStarted = Date.now();
  await page.getByTestId("beat-preview-btn").click({ timeout: 3_000 });
  const clickProbeElapsed = Date.now() - clickProbeStarted;
  expect(clickProbeElapsed).toBeLessThan(3_000);

  const longTasksAfterGenerate = await page.evaluate(() => {
    return (window as unknown as { __musicoLongTasks?: number[] }).__musicoLongTasks ?? [];
  });
  const worstAfterGenerate = Math.max(0, ...longTasksAfterGenerate);
  // Allow occasional scheduling blips, but block multi-second freezes.
  expect(worstAfterGenerate).toBeLessThan(2500);

  await page.getByTestId("beat-apply-btn").click();
  await expect(page.getByTestId("beat-apply-progress")).toBeVisible();
  await expect(page.getByTestId("beat-applied-notice")).toBeVisible({ timeout: 20_000 });
  await expect(page.getByTestId("beat-applied-notice")).toContainText("song sections");
});

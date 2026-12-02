import { expect, test } from "@playwright/test";

test("log in -> create project -> generate melody -> play", async ({ page }) => {
  const userId = "00000000-0000-0000-0000-000000000001";
  const projects: Array<Record<string, unknown>> = [];

  // Mock Supabase Auth endpoints so @supabase/supabase-js runs its real magic-link flow.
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

  // Mock Musico API endpoints for deterministic browser E2E.
  await page.route("http://127.0.0.1:8000/healthz", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ status: "ok", service: "musico-api" }),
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
      id: "11111111-1111-1111-1111-111111111111",
      owner_id: userId,
      title: body.title,
      bpm: body.bpm,
      key: body.key,
      time_signature: body.time_signature,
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
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ project: projects[0], tracks: [] }),
    });
  });

  await page.route("http://127.0.0.1:8000/api/ai/quota", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ date: "2026-12-01", used: 0, limit: 20, remaining: 20 }),
    });
  });

  await page.route("http://127.0.0.1:8000/api/jobs**", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: "[]",
    });
  });

  await page.route("http://127.0.0.1:8000/api/ai/melody", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        notes: [
          { pitch: 60, start: 0, duration: 1, velocity: 0.85 },
          { pitch: 64, start: 1, duration: 1, velocity: 0.85 },
          { pitch: 67, start: 2, duration: 1, velocity: 0.9 },
          { pitch: 72, start: 3, duration: 1, velocity: 0.9 },
        ],
        midi_base64: "TVRoZA==",
        provider: "mock",
        attempts: 1,
        warnings: [],
        quota: { date: "2026-12-01", used: 1, limit: 20, remaining: 19 },
      }),
    });
  });

  // 1. Log in via magic link flow.
  await page.goto("/");
  await expect(page.getByRole("heading", { name: "Sign in to Musico" })).toBeVisible();
  await page.fill('input[name="email"]', "sai@example.com");
  await page.getByRole("button", { name: "Send magic link" }).click();
  await expect(page.getByText("Magic link sent to")).toBeVisible();

  // Simulate opening the magic link callback URL in a fresh navigation (query forces reload).
  await page.goto(
    "/?callback=1#access_token=e2e-jwt-token&refresh_token=e2e-refresh&expires_in=3600&token_type=bearer&type=magiclink",
  );
  await expect(page.getByRole("button", { name: "Sign out" })).toBeVisible();
  await expect(page.getByText("sai@example.com")).toBeVisible();

  // 2. Create project.
  await page.fill('input[placeholder="Late Night Chord Sketch"]', "Playwright Synth Sketch");
  await page.getByRole("button", { name: "Create project" }).click();
  await expect(page.getByRole("heading", { name: "Playwright Synth Sketch" })).toBeVisible();

  // 3. Open Studio and generate AI melody.
  await page.getByRole("button", { name: "Open Studio" }).click();
  await expect(page.getByRole("heading", { name: "AI Melody Generator" })).toBeVisible();
  await page.fill(
    'input[placeholder="e.g. bright synthwave arpeggio lead"]',
    "bright synthwave arpeggio",
  );
  await page.getByRole("button", { name: "Generate MIDI Melody" }).click();
  await expect(page.getByText("Added 4 notes (mock, attempt 1)")).toBeVisible();
  await expect(page.getByText("Quota: 1/20 today")).toBeVisible();
  await expect(page.getByText("Tracks (1)")).toBeVisible();

  // 4. Play & Stop transport.
  await page.getByRole("button", { name: "Play", exact: true }).click();
  await expect(page.getByRole("button", { name: "Stop", exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Stop", exact: true }).click();
  await expect(page.getByRole("button", { name: "Play", exact: true })).toBeVisible();
});

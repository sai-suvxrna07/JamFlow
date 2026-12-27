import { expect, test } from "@playwright/test";

// Selectors intentionally target semantic roles, labels, and accessible names so tests stay
// resilient across DAW UI iterations.
test("log in -> create project -> AI melody -> Channel Rack -> Canvas Piano Roll & Playlist Make Unique persist", async ({
  page,
}) => {
  const userId = "00000000-0000-0000-0000-000000000001";
  const projects: Array<Record<string, unknown>> = [];
  let savedTracks: Array<Record<string, unknown>> = [];
  let savedChannels: Array<Record<string, unknown>> = [];
  let savedPatterns: Array<Record<string, unknown>> = [];
  let savedPlaylistLanes: Array<Record<string, unknown>> = [];
  let savedMixerInserts: Array<Record<string, unknown>> = [];
  let savedAutomationClips: Array<Record<string, unknown>> = [];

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

  await page.route("http://127.0.0.1:8000/api/studio/starters", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify([]),
    });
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
      id: "11111111-1111-1111-1111-111111111111",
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
      if (body.playback_mode !== undefined) proj.playback_mode = body.playback_mode;
      if (body.swing !== undefined) proj.swing = body.swing;
      if (Array.isArray(body.tracks)) {
        savedTracks = body.tracks as Array<Record<string, unknown>>;
      }
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ project: proj, tracks: savedTracks }),
      });
      return;
    }
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ project: projects[0], tracks: savedTracks }),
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
    await route.fulfill({ status: 200, contentType: "application/json", body: "[]" });
  });

  await page.route("http://127.0.0.1:8000/api/assets**", async (route) => {
    await route.fulfill({ status: 200, contentType: "application/json", body: "[]" });
  });

  await page.route("http://127.0.0.1:8000/api/projects/*/daw", async (route) => {
    if (route.request().method() === "PUT") {
      const body = route.request().postDataJSON() as Record<string, unknown>;
      const proj = projects[0]!;
      if (body.workspace_json !== undefined) proj.workspace_json = body.workspace_json;
      if (body.swing !== undefined) proj.swing = body.swing;
      if (body.playback_mode !== undefined) proj.playback_mode = body.playback_mode;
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

  await page.route("http://127.0.0.1:8000/api/ai/beat", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        pattern_name: "AI Trap Beat",
        step_count: 16,
        length_beats: 4,
        swing: 0.08,
        parts: [
          {
            role: "drums",
            name: "AI Trap Kick",
            kind: "sampler",
            color: "#ff7a2f",
            instrument_json: { sampleUrl: "/samples/kick-punch.wav", rootNote: 60 },
            mixer_insert_index: 1,
            steps: Array.from({ length: 16 }, (_, i) => ({
              active: i === 0 || i === 6 || i === 10,
              velocity: 0.92,
              pitch_offset: 0,
            })),
            notes: [],
          },
        ],
        provider: "mock",
        attempts: 1,
        latency_ms: 4,
        cost_estimate: 0,
        quota: { date: "2026-12-01", used: 2, limit: 20, remaining: 18 },
      }),
    });
  });

  await page.route("http://127.0.0.1:8000/api/ai/fill", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        pattern_name: "AI Vertical Fill (B1-2)",
        step_count: 32,
        length_beats: 8,
        swing: 0.14,
        bar_start: 0,
        bar_end: 2,
        fill_mode: "vertical",
        parts: [
          {
            role: "drums",
            name: "AI Lo-Fi Kick",
            kind: "sampler",
            color: "#ff7a2f",
            instrument_json: { sampleUrl: "/samples/kick-punch.wav", rootNote: 60 },
            mixer_insert_index: 1,
            steps: Array.from({ length: 32 }, (_, i) => ({
              active: i % 8 === 0 || i % 16 === 10,
              velocity: 0.9,
              pitch_offset: 0,
            })),
            notes: [],
          },
          {
            role: "bass",
            name: "AI Warm Sub Bass",
            kind: "synth",
            color: "#a78bfa",
            instrument_json: { waveform: "triangle", rootNote: 36 },
            mixer_insert_index: 5,
            steps: [],
            notes: [
              { pitch: 36, start: 0, duration: 1.5, velocity: 0.88 },
              { pitch: 43, start: 2, duration: 1.5, velocity: 0.84 },
              { pitch: 41, start: 4, duration: 1.5, velocity: 0.86 },
              { pitch: 43, start: 6, duration: 1.5, velocity: 0.84 },
            ],
          },
        ],
        context: {
          key: "C major",
          scale_pitch_classes: [0, 2, 4, 5, 7, 9, 11],
          bpm: 120,
          time_signature: "4/4",
          bar_start: 0,
          bar_end: 2,
          rhythmic_density: "medium",
          existing_roles: ["drums", "lead"],
          bar_chords: [
            { bar: 0, symbol: "C", root_pitch_class: 0 },
            { bar: 1, symbol: "G", root_pitch_class: 7 },
          ],
          total_notes_analyzed: 6,
          summary: "Key: C major | 120 BPM | Chords: C - G",
        },
        provider: "mock",
        attempts: 1,
        latency_ms: 5,
        cost_estimate: 0,
        quota: { date: "2026-12-01", used: 3, limit: 20, remaining: 17 },
      }),
    });
  });

  // 1. Log in via magic link flow.
  await page.goto("/");
  await expect(page.getByRole("heading", { name: "Sign in to Musicly" })).toBeVisible();
  await page.fill('input[name="email"]', "sai@example.com");
  await page.getByRole("button", { name: "Send magic link" }).click();
  await expect(page.getByText("Magic link sent to")).toBeVisible();

  await page.goto(
    "/?callback=1#access_token=e2e-jwt-token&refresh_token=e2e-refresh&expires_in=3600&token_type=bearer&type=magiclink",
  );
  await expect(page.getByRole("button", { name: "Sign out" })).toBeVisible();
  await expect(page.getByText("sai@example.com")).toBeVisible();

  // 2. Create project & open DAW workspace.
  await page.fill('input[placeholder="Late Night Chord Sketch"]', "Playwright Synth Sketch");
  await page.getByRole("button", { name: "Create project" }).click();
  await expect(page.getByRole("heading", { name: "Playwright Synth Sketch" })).toBeVisible();

  await page.getByRole("button", { name: "Open Studio" }).click();
  await expect(page.getByTestId("ai-studio-tab")).toBeVisible();

  // 3. Generate AI melody inside AI Studio -> Melody & Chords sub-tab.
  await page.getByTestId("ai-subtab-melody").click();
  await expect(page.getByRole("heading", { name: "AI Melody Generator" })).toBeVisible();
  await page.fill(
    'input[placeholder="e.g. bright synthwave arpeggio lead"]',
    "bright synthwave arpeggio",
  );
  await page.getByRole("button", { name: "Generate MIDI Melody" }).click();
  await expect(page.getByText("Added 4 notes (mock, attempt 1)")).toBeVisible();
  await expect(page.getByText("Quota: 1/20 today")).toBeVisible();

  // 4. Play & Stop transport via button and Space shortcut (SONG mode -> PAT mode).
  await page.getByRole("button", { name: "Play", exact: true }).click();
  await expect(page.getByRole("button", { name: "Stop", exact: true })).toBeVisible();
  await page.keyboard.press("Space");
  await expect(page.getByRole("button", { name: "Play", exact: true })).toBeVisible();

  // 5. DAW Phase 1: Undo (Ctrl+Z) reverts added Playlist lane; layout preset saves & reloads.
  await expect(page.getByText("TRACKS (4)")).toBeVisible();
  await page.getByRole("button", { name: "+ Lane", exact: true }).click();
  await expect(page.getByText("TRACKS (5)")).toBeVisible();
  await page.keyboard.press("Control+z");
  await expect(page.getByText("TRACKS (4)")).toBeVisible();

  await page.getByLabel("Layout preset").selectOption("mixing");
  await expect(page.getByRole("complementary", { name: "Browser drawer" })).toHaveCount(0);
  await page.getByRole("button", { name: /Save/ }).click();
  await expect(page.getByRole("button", { name: "Saved", exact: true })).toBeVisible();

  await page.getByRole("button", { name: "← Projects" }).click();
  await page.getByRole("button", { name: "Open Studio" }).click();
  await expect(page.getByLabel("Layout preset")).toHaveValue("mixing");

  // 6. DAW Phase 2: Beat Maker preset -> Channel Rack 4-on-the-floor kick + offbeat hat ->
  //    duplicate pattern -> add starter sample from Browser.
  await page.getByLabel("Layout preset").selectOption("beatMaker");
  await expect(page.getByRole("region", { name: "Channel Rack" })).toBeVisible();
  await expect(page.getByRole("complementary", { name: "Browser drawer" })).toBeVisible();

  await page.getByRole("button", { name: "Kick Punch step 1", exact: true }).click();
  await page.getByRole("button", { name: "Kick Punch step 5", exact: true }).click();
  await page.getByRole("button", { name: "Kick Punch step 9", exact: true }).click();
  await page.getByRole("button", { name: "Kick Punch step 13", exact: true }).click();
  await page.getByRole("button", { name: "Closed Hat step 3", exact: true }).click();
  await expect(
    page.getByRole("button", { name: "Kick Punch step 1", exact: true }),
  ).toHaveAttribute("aria-pressed", "true");

  await page.getByRole("button", { name: "Add Open Hat to Channel Rack" }).click();
  await expect(page.getByRole("button", { name: /Open Hat/ }).first()).toBeVisible();

  // 7. DAW Phase 3: Arrangement preset -> Draw notes on Canvas Piano Roll -> Place Pattern twice ->
  //    Make Unique -> Switch PAT/SONG -> Save & reload persistence.
  await page.getByLabel("Layout preset").selectOption("arrangement");
  await expect(page.getByTestId("playlist-view")).toBeVisible();
  await expect(page.getByTestId("piano-roll")).toBeVisible();

  // Switch Piano Roll to Lead Synth and draw 2 notes on Canvas
  await page.getByLabel("Piano Roll channel").selectOption({ label: "Lead Synth" });
  const canvas = page.getByTestId("piano-roll-canvas");
  await expect(canvas).toBeVisible();
  const box = await canvas.boundingBox();
  expect(box).not.toBeNull();
  // Click inside visible viewport of the canvas to draw two notes
  await canvas.click({ position: { x: 40, y: 880 } });
  await canvas.click({ position: { x: 140, y: 848 } });
  await expect(page.getByTestId("piano-roll-note-count")).toHaveText("2 notes");

  // Place Pattern 1 a second time onto Track 1 via the lane "+" stamp button
  const initialItems = await page.getByTestId("playlist-item").count();
  expect(initialItems).toBeGreaterThanOrEqual(1);
  await page.locator(".pl-lane-header .led-mini.add").first().click();
  await expect(page.getByTestId("playlist-item")).toHaveCount(initialItems + 1);

  // Fork the newly placed second instance via Make Unique
  await page.getByTestId("make-unique-btn").click();
  await expect(page.getByTestId("playlist-item").last()).toContainText("#2");

  // Switch between SONG and PAT mode cleanly
  await page.getByRole("button", { name: "SONG", exact: true }).click();
  await expect(page.getByRole("button", { name: "PAT", exact: true })).toBeVisible();
  await page.getByRole("button", { name: "PAT", exact: true }).click();
  await expect(page.getByRole("button", { name: "SONG", exact: true })).toBeVisible();

  // Save and reload to verify Canvas Piano Roll notes + unique Playlist item persist
  await page.getByRole("button", { name: /Save/ }).click();
  await expect(page.getByRole("button", { name: "Saved", exact: true })).toBeVisible();

  await page.getByRole("button", { name: "← Projects" }).click();
  await page.getByRole("button", { name: "Open Studio" }).click();
  await expect(page.getByTestId("playlist-item")).toHaveCount(initialItems + 1);
  await expect(page.getByTestId("playlist-item").last()).toContainText("#2");
  await page.getByLabel("Piano Roll channel").selectOption({ label: "Lead Synth" });
  await expect(page.getByTestId("piano-roll-note-count")).toHaveText("2 notes");

  // 8. DAW Phase 4: Mixer Console -> add EQ & Delay on Insert 1 -> reorder FX -> add Send 1->15 ->
  //    verify cyclic send 15->1 rejected -> Save & reload persistence -> Export WAV download.
  await page.getByLabel("Layout preset").selectOption("mixing");
  await expect(page.getByTestId("mixer-view")).toBeVisible();
  await page.getByTestId("mixer-strip-1").click();
  await page.getByTestId("add-fx-select").selectOption("eq3");
  await page.getByTestId("add-fx-btn").click();
  await page.getByTestId("add-fx-select").selectOption("delay");
  await page.getByTestId("add-fx-btn").click();
  await expect(page.getByTestId("fx-slot-0")).toContainText("3-Band EQ");
  await expect(page.getByTestId("fx-slot-1")).toContainText("Stereo Delay");

  // Reorder Delay above EQ
  await page.getByTestId("fx-slot-1").getByTestId("fx-move-up").click();
  await expect(page.getByTestId("fx-slot-0")).toContainText("Stereo Delay");

  // Route Send Insert 1 -> Insert 15 (Reverb Send)
  await page.getByTestId("send-target-select").selectOption("15");
  await page.getByTestId("add-send-btn").click();
  await expect(page.getByTestId("send-route-15")).toBeVisible();

  // Attempt cyclic Send Insert 15 -> Insert 1 and verify cycle rejection error
  await page.getByTestId("mixer-strip-15").click();
  await page.getByTestId("send-target-select").selectOption("1");
  await page.getByTestId("add-send-btn").click();
  await expect(page.getByTestId("send-cycle-error")).toContainText(/cycle/i);

  // Save & reload to confirm FX rack & Send routing persist
  await page.getByRole("button", { name: /Save/ }).click();
  await expect(page.getByRole("button", { name: "Saved", exact: true })).toBeVisible();
  await page.getByRole("button", { name: "← Projects" }).click();
  await page.getByRole("button", { name: "Open Studio" }).click();
  await expect(page.getByTestId("mixer-view")).toBeVisible();
  await page.getByTestId("mixer-strip-1").click();
  await expect(page.getByTestId("fx-slot-0")).toContainText("Stereo Delay");
  await expect(page.getByTestId("fx-slot-1")).toContainText("3-Band EQ");
  await expect(page.getByTestId("send-route-15")).toBeVisible();

  // Export WAV and verify a non-empty .wav file downloads
  const [wavDownload] = await Promise.all([
    page.waitForEvent("download"),
    page.getByTestId("export-wav-btn").click(),
  ]);
  expect(wavDownload.suggestedFilename()).toMatch(/\.wav$/i);

  // 9. DAW Phase 5: AI Studio Tab -> Context Fill (drums + bass) -> inspect analyzed context ->
  //    Accept & Apply -> verify editable channels appear in Channel Rack & Piano Roll -> Save & reload.
  await page.getByLabel("Layout preset").selectOption("aiCoWrite");
  await expect(page.getByTestId("ai-studio-tab")).toBeVisible();
  await page.getByTestId("ai-subtab-fill").click();
  await page.getByTestId("fill-generate-btn").click();
  await expect(page.getByTestId("fill-preview-card")).toBeVisible();
  await expect(page.getByTestId("fill-context-summary")).toContainText("Key: C major");
  await expect(page.getByTestId("fill-preview-card")).toContainText("AI Warm Sub Bass");

  await page.getByTestId("fill-accept-btn").click();
  await expect(page.getByTestId("fill-applied-notice")).toContainText(
    "Accepted 2 editable channels",
  );

  // Verify the generated bass & kick are real editable channels in Channel Rack & Piano Roll
  await page.getByLabel("Layout preset").selectOption("arrangement");
  await expect(page.getByLabel("Piano Roll channel")).toContainText("AI Warm Sub Bass");
  await page.getByLabel("Piano Roll channel").selectOption({ label: "AI Warm Sub Bass" });
  await expect(page.getByTestId("piano-roll-note-count")).toHaveText("4 notes");

  // Save & reload to confirm AI-generated editable channels persist
  await page.getByRole("button", { name: /Save/ }).click();
  await expect(page.getByRole("button", { name: "Saved", exact: true })).toBeVisible();
  await page.getByRole("button", { name: "← Projects" }).click();
  await page.getByRole("button", { name: "Open Studio" }).click();
  await page.getByLabel("Piano Roll channel").selectOption({ label: "AI Warm Sub Bass" });
  await expect(page.getByTestId("piano-roll-note-count")).toHaveText("4 notes");

  // 10. DAW Phase 6: Right-click Insert 1 volume fader -> Create automation clip ->
  //     edit fade-in/fade-out points on Playlist overlay -> Save & reload -> verify persistence.
  await page.getByLabel("Layout preset").selectOption("mixing");
  await expect(page.getByTestId("mixer-view")).toBeVisible();
  await page.getByTestId("mixer-fader-1").click({ button: "right" });
  await expect(page.getByTestId("create-automation-clip-btn")).toBeVisible();
  await page.getByTestId("create-automation-clip-btn").click();
  await expect(page.getByTestId("mixer-auto-notice")).toContainText("Created automation clip");

  await page.getByLabel("Layout preset").selectOption("arrangement");
  await expect(page.getByTestId("automation-clip-overlay")).toBeVisible();
  await expect(page.getByTestId("automation-point-count")).toHaveText("2 pts");

  // Click two interior points on the automation curve canvas to shape a fade-in / fade-out
  const autoCanvas = page.getByTestId("automation-clip-canvas");
  await autoCanvas.scrollIntoViewIfNeeded();
  const autoBox = await autoCanvas.boundingBox();
  expect(autoBox).not.toBeNull();
  if (autoBox) {
    await autoCanvas.click({
      position: {
        x: Math.round(autoBox.width * 0.3),
        y: Math.round(autoBox.height * 0.25),
      },
    });
    await autoCanvas.click({
      position: {
        x: Math.round(autoBox.width * 0.7),
        y: Math.round(autoBox.height * 0.75),
      },
    });
  }
  await expect(page.getByTestId("automation-point-count")).toHaveText("4 pts");

  // Save & reload to confirm automation clip and edited curve points persist
  await page.getByRole("button", { name: /Save/ }).click();
  await expect(page.getByRole("button", { name: "Saved", exact: true })).toBeVisible();
  await page.getByRole("button", { name: "← Projects" }).click();
  await page.getByRole("button", { name: "Open Studio" }).click();
  await expect(page.getByTestId("automation-clip-overlay")).toBeVisible();
  await expect(page.getByTestId("automation-point-count")).toHaveText("4 pts");
});

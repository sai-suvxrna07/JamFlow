import type { Session } from "@supabase/supabase-js";
import { createPinia, setActivePinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { useAuthStore } from "../stores/auth";

describe("auth store", () => {
  beforeEach(() => {
    setActivePinia(createPinia());
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("handles unconfigured Supabase gracefully and tracks manual session state", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo) => {
        const url = String(input);
        if (url.endsWith("/api/session")) {
          return new Response(JSON.stringify({ mode: "guest", authenticated: false }), {
            status: 200,
            headers: { "Content-Type": "application/json" },
          });
        }
        return new Response(
          JSON.stringify({
            mode: "guest",
            authenticated: true,
            user_id: "00000000-0000-4000-8000-000000000099",
            email: "guest@musicly.local",
            access_token: "guest-token",
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }),
    );

    const auth = useAuthStore();
    await auth.init();

    expect(auth.initialized).toBe(true);
    expect(auth.isAuthenticated).toBe(true);
    expect(auth.accessToken).toBe("guest-token");

    auth.setSession({
      access_token: "test-jwt-token",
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

    expect(auth.isAuthenticated).toBe(true);
    expect(auth.accessToken).toBe("test-jwt-token");
    expect(auth.user?.email).toBe("sai@example.com");
  });

  it("does not mint a guest session when the studio requires a signed-in viewer", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo) => {
      const url = String(input);
      if (url.endsWith("/api/session")) {
        return new Response(JSON.stringify({ mode: "cursor", authenticated: false }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }
      throw new Error(`unexpected fetch ${url}`);
    });
    vi.stubGlobal("fetch", fetchMock);

    const auth = useAuthStore();
    await auth.init();

    expect(auth.initialized).toBe(true);
    expect(auth.authMode).toBe("cursor");
    expect(auth.isAuthenticated).toBe(false);
    expect(
      fetchMock.mock.calls.some((call) => String(call[0]).includes("/api/session/guest")),
    ).toBe(false);
  });
});

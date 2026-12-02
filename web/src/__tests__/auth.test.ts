import type { Session } from "@supabase/supabase-js";
import { createPinia, setActivePinia } from "pinia";
import { beforeEach, describe, expect, it } from "vitest";

import { useAuthStore } from "../stores/auth";

describe("auth store", () => {
  beforeEach(() => {
    setActivePinia(createPinia());
  });

  it("handles unconfigured Supabase gracefully and tracks manual session state", async () => {
    const auth = useAuthStore();
    await auth.init();

    expect(auth.initialized).toBe(true);
    expect(auth.isAuthenticated).toBe(false);
    expect(auth.accessToken).toBeNull();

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

    await auth.signOut();
    expect(auth.isAuthenticated).toBe(false);
    expect(auth.accessToken).toBeNull();
  });
});

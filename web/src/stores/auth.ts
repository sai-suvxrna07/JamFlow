import type { Session, Subscription, User } from "@supabase/supabase-js";
import { defineStore } from "pinia";
import { computed, ref } from "vue";

import { getApiBaseUrl } from "../lib/api";
import { isSupabaseConfigured, supabase } from "../lib/supabase";

const GUEST_TOKEN_KEY = "musicly.guest.token";

function readGuestToken(): string | null {
  try {
    return typeof localStorage === "undefined" ? null : localStorage.getItem(GUEST_TOKEN_KEY);
  } catch {
    return null;
  }
}

function writeGuestToken(token: string | null): void {
  try {
    if (typeof localStorage === "undefined") return;
    if (token) localStorage.setItem(GUEST_TOKEN_KEY, token);
    else localStorage.removeItem(GUEST_TOKEN_KEY);
  } catch {
    // Ignore storage quota / privacy-mode failures.
  }
}

interface SessionInfo {
  mode: string;
  authenticated: boolean;
  user_id?: string | null;
  email?: string | null;
  access_token?: string | null;
}

export const useAuthStore = defineStore("auth", () => {
  const session = ref<Session | null>(null);
  const user = ref<User | null>(null);
  const initialized = ref(false);
  const loading = ref(false);
  const error = ref<string | null>(null);
  const magicLinkSentTo = ref<string | null>(null);
  const authMode = ref<"supabase" | "guest" | "cursor">("guest");

  let authSubscription: Subscription | null = null;

  const isConfigured = isSupabaseConfigured;
  const isAuthenticated = computed(
    () =>
      Boolean(session.value?.access_token) || (authMode.value === "cursor" && Boolean(user.value)),
  );
  const accessToken = computed(() => session.value?.access_token ?? null);

  function setSession(nextSession: Session | null): void {
    session.value = nextSession;
    user.value = nextSession?.user ?? null;
  }

  function applyLocalSession(info: SessionInfo, token: string | null): void {
    const userId = info.user_id || "00000000-0000-4000-8000-000000000001";
    const email =
      info.email || (info.mode === "cursor" ? "studio@musicly.local" : "guest@musicly.local");
    authMode.value =
      info.mode === "cursor" ? "cursor" : info.mode === "supabase" ? "supabase" : "guest";
    setSession({
      access_token: token || (info.mode === "cursor" ? "cursor-session" : ""),
      token_type: "bearer",
      expires_in: 3600,
      refresh_token: "",
      user: {
        id: userId,
        email,
        app_metadata: {},
        user_metadata: {},
        aud: "authenticated",
        created_at: new Date().toISOString(),
      },
    } as Session);
  }

  async function fetchSessionInfo(): Promise<SessionInfo> {
    const response = await fetch(`${getApiBaseUrl()}/api/session`);
    if (!response.ok) {
      throw new Error("Could not reach the Musicly session service.");
    }
    return (await response.json()) as SessionInfo;
  }

  async function startGuestSession(): Promise<void> {
    const stored = readGuestToken();
    if (stored) {
      applyLocalSession(
        { mode: "guest", authenticated: true, email: "guest@musicly.local" },
        stored,
      );
      return;
    }
    const response = await fetch(`${getApiBaseUrl()}/api/session/guest`, { method: "POST" });
    if (!response.ok) {
      throw new Error("Could not start a Musicly studio session.");
    }
    const info = (await response.json()) as SessionInfo;
    if (info.mode === "cursor" && info.authenticated) {
      applyLocalSession(info, null);
      return;
    }
    if (!info.access_token) {
      throw new Error("Guest session did not return a token.");
    }
    writeGuestToken(info.access_token);
    applyLocalSession(info, info.access_token);
  }

  async function init(): Promise<void> {
    if (initialized.value) {
      return;
    }
    loading.value = true;
    error.value = null;
    try {
      if (supabase) {
        authMode.value = "supabase";
        const { data, error: sessionError } = await supabase.auth.getSession();
        if (sessionError) {
          throw sessionError;
        }
        setSession(data.session);

        const { data: listener } = supabase.auth.onAuthStateChange((_event, nextSession) => {
          setSession(nextSession);
        });
        authSubscription = listener.subscription;
        return;
      }

      const info = await fetchSessionInfo();
      if (info.mode === "cursor") {
        authMode.value = "cursor";
        if (info.authenticated) {
          applyLocalSession(info, null);
        } else {
          error.value = "A signed-in studio session is required.";
        }
        return;
      }
      if (info.mode === "supabase") {
        authMode.value = "supabase";
        return;
      }
      await startGuestSession();
    } catch (err) {
      error.value = err instanceof Error ? err.message : "Failed to initialize authentication.";
      if (!supabase) {
        try {
          const info = await fetchSessionInfo();
          if (info.mode === "cursor") {
            authMode.value = "cursor";
            if (info.authenticated) {
              applyLocalSession(info, null);
              error.value = null;
            }
            return;
          }
          await startGuestSession();
          error.value = null;
        } catch (guestErr) {
          error.value =
            guestErr instanceof Error ? guestErr.message : "Failed to start a studio session.";
        }
      }
    } finally {
      loading.value = false;
      initialized.value = true;
    }
  }

  async function signInWithMagicLink(email: string): Promise<void> {
    const trimmed = email.trim();
    if (!trimmed) {
      error.value = "Enter your email address.";
      return;
    }
    if (!supabase) {
      error.value = "Supabase is not configured. Set VITE_SUPABASE_URL and VITE_SUPABASE_ANON_KEY.";
      return;
    }

    loading.value = true;
    error.value = null;
    magicLinkSentTo.value = null;
    try {
      const redirectTo = typeof window !== "undefined" ? window.location.origin : undefined;
      const { error: authError } = await supabase.auth.signInWithOtp({
        email: trimmed,
        options: { emailRedirectTo: redirectTo },
      });
      if (authError) {
        throw authError;
      }
      magicLinkSentTo.value = trimmed;
    } catch (err) {
      error.value = err instanceof Error ? err.message : "Could not send magic link.";
    } finally {
      loading.value = false;
    }
  }

  async function signInWithGitHub(): Promise<void> {
    if (!supabase) {
      error.value = "Supabase is not configured. Set VITE_SUPABASE_URL and VITE_SUPABASE_ANON_KEY.";
      return;
    }

    loading.value = true;
    error.value = null;
    try {
      const redirectTo = typeof window !== "undefined" ? window.location.origin : undefined;
      const { error: authError } = await supabase.auth.signInWithOAuth({
        provider: "github",
        options: { redirectTo },
      });
      if (authError) {
        throw authError;
      }
    } catch (err) {
      error.value = err instanceof Error ? err.message : "GitHub sign-in failed.";
    } finally {
      loading.value = false;
    }
  }

  async function signOut(): Promise<void> {
    error.value = null;
    magicLinkSentTo.value = null;
    if (supabase) {
      const { error: signOutError } = await supabase.auth.signOut();
      if (signOutError) {
        error.value = signOutError.message;
        return;
      }
      setSession(null);
      return;
    }
    writeGuestToken(null);
    setSession(null);
    initialized.value = false;
    await init();
  }

  function dispose(): void {
    authSubscription?.unsubscribe();
    authSubscription = null;
  }

  return {
    isConfigured,
    session,
    user,
    initialized,
    loading,
    error,
    magicLinkSentTo,
    authMode,
    isAuthenticated,
    accessToken,
    setSession,
    init,
    signInWithMagicLink,
    signInWithGitHub,
    signOut,
    dispose,
  };
});

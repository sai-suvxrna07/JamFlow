import type { Session, Subscription, User } from "@supabase/supabase-js";
import { defineStore } from "pinia";
import { computed, ref } from "vue";

import { isSupabaseConfigured, supabase } from "../lib/supabase";

export const useAuthStore = defineStore("auth", () => {
  const session = ref<Session | null>(null);
  const user = ref<User | null>(null);
  const initialized = ref(false);
  const loading = ref(false);
  const error = ref<string | null>(null);
  const magicLinkSentTo = ref<string | null>(null);

  let authSubscription: Subscription | null = null;

  const isConfigured = isSupabaseConfigured;
  const isAuthenticated = computed(() => Boolean(session.value?.access_token));
  const accessToken = computed(() => session.value?.access_token ?? null);

  function setSession(nextSession: Session | null): void {
    session.value = nextSession;
    user.value = nextSession?.user ?? null;
  }

  async function init(): Promise<void> {
    if (initialized.value) {
      return;
    }
    if (!supabase) {
      initialized.value = true;
      return;
    }

    loading.value = true;
    error.value = null;
    try {
      const { data, error: sessionError } = await supabase.auth.getSession();
      if (sessionError) {
        throw sessionError;
      }
      setSession(data.session);

      const { data: listener } = supabase.auth.onAuthStateChange((_event, nextSession) => {
        setSession(nextSession);
      });
      authSubscription = listener.subscription;
    } catch (err) {
      error.value = err instanceof Error ? err.message : "Failed to initialize authentication.";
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
    }
    setSession(null);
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

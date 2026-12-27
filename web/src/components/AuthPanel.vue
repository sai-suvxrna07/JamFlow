<script setup lang="ts">
import { ref } from "vue";

import { useAuthStore } from "../stores/auth";

const auth = useAuthStore();
const email = ref("");

async function handleMagicLink(): Promise<void> {
  await auth.signInWithMagicLink(email.value);
}
</script>

<template>
  <section class="card auth-card">
    <h2>Sign in to Musicly</h2>
    <p class="muted">
      Use a one-time email magic link or your GitHub account to access your private projects.
    </p>

    <div v-if="!auth.isConfigured" class="notice" role="status">
      <strong>Supabase is not configured yet.</strong>
      <p>
        Set <code>VITE_SUPABASE_URL</code> and <code>VITE_SUPABASE_ANON_KEY</code> in the root
        <code>.env</code> file (see <code>README.md</code>) and restart <code>make dev</code>.
      </p>
    </div>

    <form class="stack" @submit.prevent="handleMagicLink">
      <label class="field">
        <span>Email address</span>
        <input
          v-model="email"
          type="email"
          name="email"
          autocomplete="email"
          placeholder="you@example.com"
          :disabled="!auth.isConfigured || auth.loading"
          required
        />
      </label>

      <button type="submit" class="btn primary" :disabled="!auth.isConfigured || auth.loading">
        {{ auth.loading ? "Sending…" : "Send magic link" }}
      </button>
    </form>

    <div class="divider"><span>or</span></div>

    <button
      type="button"
      class="btn secondary full-width"
      :disabled="!auth.isConfigured || auth.loading"
      @click="auth.signInWithGitHub()"
    >
      Continue with GitHub
    </button>

    <p v-if="auth.magicLinkSentTo" class="feedback success" role="status">
      Magic link sent to <strong>{{ auth.magicLinkSentTo }}</strong>. Check your inbox to finish
      signing in.
    </p>

    <p v-if="auth.error" class="feedback error" role="alert">
      {{ auth.error }}
    </p>
  </section>
</template>

<style scoped>
.auth-card {
  max-width: 440px;
  margin: 2rem auto 0;
}

h2 {
  margin: 0 0 0.4rem;
  font-size: 1.35rem;
}

.notice {
  margin: 1rem 0;
  padding: 0.9rem 1rem;
  border: 1px solid #3c3422;
  border-radius: 8px;
  background: #1d1a12;
  color: #f4d694;
  font-size: 0.875rem;
}

.notice p {
  margin: 0.4rem 0 0;
}

.divider {
  display: flex;
  align-items: center;
  gap: 0.75rem;
  margin: 1.1rem 0;
  color: #7d879b;
  font-size: 0.8rem;
  text-transform: uppercase;
  letter-spacing: 0.06em;
}

.divider::before,
.divider::after {
  content: "";
  flex: 1;
  height: 1px;
  background: #242936;
}

.full-width {
  width: 100%;
}
</style>

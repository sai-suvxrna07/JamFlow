<script setup lang="ts">
import { computed, onMounted, onUnmounted, watch } from "vue";

import AuthPanel from "./components/AuthPanel.vue";
import ProjectsPanel from "./components/ProjectsPanel.vue";
import WorkspaceShell from "./components/WorkspaceShell.vue";
import { useAuthStore } from "./stores/auth";
import { useDawStore } from "./stores/daw";
import { useHealthStore } from "./stores/health";
import { useProjectsStore } from "./stores/projects";
import { useTimelineStore } from "./stores/timeline";

const health = useHealthStore();
const auth = useAuthStore();
const projects = useProjectsStore();
const timeline = useTimelineStore();
const daw = useDawStore();

const inStudio = computed(() => auth.isAuthenticated && Boolean(timeline.project));
const showAuthGate = computed(() => auth.authMode === "supabase" && !auth.isAuthenticated);

watch(
  () => auth.isAuthenticated,
  (signedIn) => {
    if (signedIn) {
      void projects.fetchProjects();
    } else {
      daw.reset();
      timeline.closeStudio();
      projects.reset();
    }
  },
);

async function handleOpenProject(projectId: string, autoplay = false): Promise<void> {
  await Promise.all([timeline.loadTimeline(projectId), daw.loadProjectDaw(projectId)]);
  if (autoplay) {
    await daw.toggleSongPlayback();
  }
}

async function handleBackToProjects(): Promise<void> {
  daw.reset();
  await projects.fetchProjects();
}

onMounted(() => {
  void health.checkHealth();
  void auth.init();
});

onUnmounted(() => {
  daw.reset();
  timeline.closeStudio();
  auth.dispose();
});
</script>

<template>
  <div class="shell" :class="{ 'studio-mode': inStudio }">
    <header class="topbar" :class="{ compact: inStudio }">
      <div class="brand">
        <div class="brand-mark" aria-hidden="true">M</div>
        <div>
          <h1>Musicly</h1>
          <p class="brand-sub">Browser music studio</p>
        </div>
        <span class="pill" :data-state="health.status">
          {{ health.status === "ok" ? "Studio online" : health.status }}
        </span>
      </div>

      <div v-if="auth.isAuthenticated" class="account">
        <span class="user-email">{{ auth.user?.email ?? "Studio session" }}</span>
        <button
          v-if="auth.authMode === 'supabase'"
          type="button"
          class="btn ghost"
          @click="auth.signOut()"
        >
          Sign out
        </button>
      </div>
    </header>

    <main>
      <p v-if="!auth.initialized" class="muted">Opening the studio…</p>
      <WorkspaceShell v-else-if="inStudio" @back="handleBackToProjects" />
      <ProjectsPanel v-else-if="auth.isAuthenticated" @open-project="handleOpenProject" />
      <AuthPanel v-else-if="showAuthGate" />
      <p v-else-if="auth.error" class="feedback error" role="alert">{{ auth.error }}</p>
    </main>
  </div>
</template>

<style scoped>
.shell {
  max-width: 1120px;
  margin: 0 auto;
  padding: 1.5rem 1.25rem 3.5rem;
}

.shell.studio-mode {
  max-width: none;
  padding: 0;
}

.topbar {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 1rem;
  flex-wrap: wrap;
  padding-bottom: 1.15rem;
  margin-bottom: 1.5rem;
  border-bottom: 1px solid var(--daw-border);
}

.topbar.compact {
  min-height: 52px;
  padding: 0.45rem 0.9rem;
  margin-bottom: 0;
  background: var(--daw-bg);
}

.brand {
  display: flex;
  align-items: center;
  gap: 0.75rem;
}

.brand-mark {
  width: 2.1rem;
  height: 2.1rem;
  border-radius: 0.7rem;
  display: grid;
  place-items: center;
  font-weight: 700;
  color: #04120f;
  background: linear-gradient(135deg, #2dd4bf, #38bdf8);
}

.brand h1 {
  margin: 0;
  font-size: 1.35rem;
  letter-spacing: -0.03em;
}

.brand-sub {
  margin: 0;
  font-size: 0.75rem;
  color: var(--daw-text-muted);
}

.pill {
  padding: 0.2rem 0.6rem;
  border-radius: 999px;
  border: 1px solid var(--daw-border-strong);
  background: var(--daw-panel);
  font-size: 0.75rem;
  color: #cbd5e1;
}

.pill[data-state="ok"] {
  border-color: #1f4d47;
  color: var(--daw-teal);
}

.pill[data-state="error"] {
  border-color: #5b2626;
  color: #fca5a5;
}

.account {
  display: flex;
  align-items: center;
  gap: 0.75rem;
}

.user-email {
  font-size: 0.85rem;
  color: var(--daw-text-dim);
}

@media (max-width: 420px) {
  .shell {
    padding: 1rem 0.85rem 2.5rem;
  }

  .brand-sub,
  .user-email {
    display: none;
  }
}
</style>

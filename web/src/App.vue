<script setup lang="ts">
import { onMounted, onUnmounted, watch } from "vue";

import AuthPanel from "./components/AuthPanel.vue";
import ProjectsPanel from "./components/ProjectsPanel.vue";
import StudioTimeline from "./components/StudioTimeline.vue";
import { useAuthStore } from "./stores/auth";
import { useHealthStore } from "./stores/health";
import { useProjectsStore } from "./stores/projects";
import { useTimelineStore } from "./stores/timeline";

const health = useHealthStore();
const auth = useAuthStore();
const projects = useProjectsStore();
const timeline = useTimelineStore();

watch(
  () => auth.isAuthenticated,
  (signedIn) => {
    if (signedIn) {
      void projects.fetchProjects();
    } else {
      timeline.closeStudio();
      projects.reset();
    }
  },
);

async function handleOpenProject(projectId: string): Promise<void> {
  await timeline.loadTimeline(projectId);
}

async function handleBackToProjects(): Promise<void> {
  await projects.fetchProjects();
}

onMounted(() => {
  void health.checkHealth();
  void auth.init();
});

onUnmounted(() => {
  timeline.closeStudio();
  auth.dispose();
});
</script>

<template>
  <div class="shell">
    <header class="topbar">
      <div class="brand">
        <h1>Musico</h1>
        <span class="pill" :data-state="health.status">
          API: {{ health.status === "ok" ? "online" : health.status }}
        </span>
      </div>

      <div v-if="auth.isAuthenticated" class="account">
        <span class="user-email">{{ auth.user?.email ?? "Signed in" }}</span>
        <button type="button" class="btn ghost" @click="auth.signOut()">Sign out</button>
      </div>
    </header>

    <main>
      <p v-if="!auth.initialized" class="muted">Checking session…</p>
      <StudioTimeline
        v-else-if="auth.isAuthenticated && timeline.project"
        @back="handleBackToProjects"
      />
      <ProjectsPanel v-else-if="auth.isAuthenticated" @open-project="handleOpenProject" />
      <AuthPanel v-else />
    </main>
  </div>
</template>

<style scoped>
.shell {
  max-width: 1080px;
  margin: 0 auto;
  padding: 2rem 1.5rem 4rem;
}

.topbar {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 1rem;
  flex-wrap: wrap;
  padding-bottom: 1.25rem;
  margin-bottom: 1.75rem;
  border-bottom: 1px solid #202532;
}

.brand {
  display: flex;
  align-items: center;
  gap: 0.75rem;
}

.brand h1 {
  margin: 0;
  font-size: 1.6rem;
  letter-spacing: -0.02em;
}

.pill {
  padding: 0.2rem 0.6rem;
  border-radius: 999px;
  border: 1px solid #2a3142;
  background: #151923;
  font-size: 0.75rem;
  color: #cbd5e1;
}

.pill[data-state="ok"] {
  border-color: #1f4d47;
  color: #5eead4;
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
  font-size: 0.875rem;
  color: #b4bdce;
}
</style>

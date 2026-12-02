<script setup lang="ts">
import { onMounted } from "vue";

import { useHealthStore } from "./stores/health";

const health = useHealthStore();

onMounted(() => {
  void health.checkHealth();
});
</script>

<template>
  <main class="shell">
    <header class="header">
      <p class="eyebrow">Phase 0 Skeleton</p>
      <h1>Musico</h1>
      <p class="subtitle">AI-assisted music sketchpad (Vue 3 + FastAPI + Postgres worker).</p>
    </header>

    <section class="status-card" aria-live="polite">
      <div class="status-row">
        <span class="label">API endpoint</span>
        <code>{{ health.apiBaseUrl }}/healthz</code>
      </div>
      <div class="status-row">
        <span class="label">Status</span>
        <span class="badge" :data-state="health.status">
          <template v-if="health.status === 'ok'">ok ({{ health.service }})</template>
          <template v-else-if="health.status === 'loading'">checking…</template>
          <template v-else-if="health.status === 'error'">
            error ({{ health.errorMessage }})
          </template>
          <template v-else>idle</template>
        </span>
      </div>
      <button type="button" class="refresh" @click="health.checkHealth()">Recheck /healthz</button>
    </section>
  </main>
</template>

<style scoped>
.shell {
  max-width: 640px;
  margin: 0 auto;
  padding: 4rem 1.5rem;
}

.eyebrow {
  margin: 0 0 0.5rem;
  font-size: 0.75rem;
  font-weight: 600;
  letter-spacing: 0.08em;
  text-transform: uppercase;
  color: #8b95a7;
}

h1 {
  margin: 0;
  font-size: 2.25rem;
  letter-spacing: -0.02em;
}

.subtitle {
  margin: 0.75rem 0 2rem;
  color: #b4bdce;
}

.status-card {
  display: grid;
  gap: 0.875rem;
  padding: 1.25rem;
  border: 1px solid #242936;
  border-radius: 10px;
  background: #151923;
}

.status-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 1rem;
  flex-wrap: wrap;
}

.label {
  font-size: 0.875rem;
  color: #8b95a7;
}

code {
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  font-size: 0.85rem;
  color: #d6deed;
}

.badge {
  font-size: 0.85rem;
  font-weight: 600;
}

.badge[data-state="ok"] {
  color: #5eead4;
}

.badge[data-state="error"] {
  color: #fca5a5;
}

.badge[data-state="loading"],
.badge[data-state="idle"] {
  color: #cbd5e1;
}

.refresh {
  justify-self: start;
  margin-top: 0.25rem;
  padding: 0.5rem 0.9rem;
  border: 1px solid #303749;
  border-radius: 6px;
  background: #1d2332;
  color: #f2f4f8;
  font-size: 0.875rem;
  cursor: pointer;
}

.refresh:hover {
  background: #252d40;
}
</style>

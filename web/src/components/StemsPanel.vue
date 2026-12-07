<script setup lang="ts">
import { onMounted, onUnmounted, ref } from "vue";

import { type JobRecord, createStemJob, listJobs, retryJob, uploadAudioAsset } from "../lib/api";
import { useAuthStore } from "../stores/auth";
import { useTimelineStore } from "../stores/timeline";

const auth = useAuthStore();
const timeline = useTimelineStore();

const jobs = ref<JobRecord[]>([]);
const selectedFile = ref<File | null>(null);
const uploading = ref(false);
const error = ref<string | null>(null);
let pollTimer: number | null = null;
let refreshInFlight = false;

function handleFileSelect(event: Event): void {
  const input = event.target as HTMLInputElement;
  selectedFile.value = input.files?.[0] ?? null;
}

async function refreshJobs(): Promise<void> {
  if (!auth.accessToken || !timeline.project || refreshInFlight) return;
  refreshInFlight = true;
  try {
    jobs.value = await listJobs(auth.accessToken, timeline.project.id);
    const hasActive = jobs.value.some((j) => j.status === "queued" || j.status === "running");
    if (hasActive && pollTimer === null) {
      pollTimer = window.setInterval(() => {
        void refreshJobs();
      }, 2500);
    } else if (!hasActive && pollTimer !== null) {
      window.clearInterval(pollTimer);
      pollTimer = null;
    }
  } catch {
    // Non-blocking background poll.
  } finally {
    refreshInFlight = false;
  }
}

async function handleSeparateStems(): Promise<void> {
  if (!auth.accessToken || !timeline.project || !selectedFile.value) return;
  uploading.value = true;
  error.value = null;

  try {
    const asset = await uploadAudioAsset(auth.accessToken, selectedFile.value, timeline.project.id);
    await createStemJob(auth.accessToken, asset.id, timeline.project.id);
    selectedFile.value = null;
    await refreshJobs();
  } catch (err) {
    error.value = err instanceof Error ? err.message : "Failed to start stem separation job.";
  } finally {
    uploading.value = false;
  }
}

async function handleRetry(jobId: string): Promise<void> {
  if (!auth.accessToken) return;
  error.value = null;
  try {
    await retryJob(auth.accessToken, jobId);
    await refreshJobs();
  } catch (err) {
    error.value = err instanceof Error ? err.message : "Failed to retry job.";
  }
}

function handleAddStems(job: JobRecord): void {
  const stems = job.output?.stems ?? [];
  if (stems.length > 0) {
    timeline.addStemTracksToTimeline(stems);
  }
}

onMounted(() => {
  void refreshJobs();
});

onUnmounted(() => {
  if (pollTimer !== null) {
    window.clearInterval(pollTimer);
    pollTimer = null;
  }
});
</script>

<template>
  <section class="card stems-card">
    <div class="stems-header">
      <div>
        <h3>Stem Separation (Demucs) &amp; Async Jobs</h3>
        <p class="muted">
          Upload only audio you have rights to process (WAV, MP3, OGG, FLAC, M4A, WebM · max 20 MB /
          5 min). For mic vocals, use the Vocals tab.
        </p>
      </div>
      <span class="notice-pill">MusicGen text-to-audio: CC-BY-NC 4.0 (disabled by default)</span>
    </div>

    <div class="upload-row">
      <input type="file" accept="audio/*" @change="handleFileSelect" />
      <button
        type="button"
        class="btn primary"
        :disabled="!selectedFile || uploading"
        @click="handleSeparateStems"
      >
        {{ uploading ? "Uploading…" : "Separate into 4 Stems" }}
      </button>
      <button type="button" class="btn ghost" @click="refreshJobs">Refresh jobs</button>
    </div>

    <p v-if="error" class="feedback error" role="alert">{{ error }}</p>

    <ul v-if="jobs.length > 0" class="job-list">
      <li v-for="job in jobs" :key="job.id" class="job-item">
        <div class="job-meta">
          <span class="status-pill" :data-status="job.status">{{ job.status }}</span>
          <strong>{{ job.type }}</strong>
          <span v-if="job.provider" class="muted">{{ job.provider }}</span>
          <span v-if="job.latency_ms !== null" class="muted">{{ job.latency_ms }} ms</span>
          <span v-if="job.cost_estimate !== null" class="muted">
            est ${{ job.cost_estimate.toFixed(4) }}
          </span>
        </div>

        <p v-if="job.error" class="feedback error">{{ job.error }}</p>

        <div class="job-actions">
          <button
            v-if="job.status === 'succeeded' && (job.output?.stems?.length ?? 0) > 0"
            type="button"
            class="btn secondary small"
            @click="handleAddStems(job)"
          >
            + Add {{ job.output?.stems?.length }} Stems to Timeline
          </button>
          <button
            v-if="job.status === 'failed'"
            type="button"
            class="btn primary small"
            @click="handleRetry(job.id)"
          >
            Retry job
          </button>
        </div>
      </li>
    </ul>
  </section>
</template>

<style scoped>
.stems-card {
  display: grid;
  gap: 0.9rem;
}

.stems-header {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 1rem;
  flex-wrap: wrap;
}

.stems-header h3 {
  margin: 0 0 0.25rem;
  font-size: 1rem;
}

.notice-pill {
  padding: 0.2rem 0.6rem;
  border-radius: 999px;
  border: 1px solid #3c3454;
  background: #1a1626;
  font-size: 0.72rem;
  color: #c4b5fd;
}

.upload-row {
  display: flex;
  align-items: center;
  gap: 0.75rem;
  flex-wrap: wrap;
}

.job-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: grid;
  gap: 0.65rem;
}

.job-item {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 0.75rem;
  flex-wrap: wrap;
  padding: 0.75rem;
  border: 1px solid #242936;
  border-radius: 8px;
  background: #10141d;
}

.job-meta {
  display: flex;
  align-items: center;
  gap: 0.55rem;
  flex-wrap: wrap;
  font-size: 0.85rem;
}

.status-pill {
  padding: 0.12rem 0.5rem;
  border-radius: 999px;
  font-size: 0.72rem;
  font-weight: 700;
  text-transform: uppercase;
  background: #1e2432;
  color: #cbd5e1;
}

.status-pill[data-status="succeeded"] {
  background: #123733;
  color: #5eead4;
}

.status-pill[data-status="failed"] {
  background: #3f1d1d;
  color: #fca5a5;
}

.status-pill[data-status="running"] {
  background: #1e324a;
  color: #7dd3fc;
}

.job-actions {
  display: flex;
  gap: 0.5rem;
}

.btn.small {
  padding: 0.3rem 0.6rem;
  font-size: 0.78rem;
}
</style>

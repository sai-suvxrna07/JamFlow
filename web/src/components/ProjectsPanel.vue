<script setup lang="ts">
import { onMounted, reactive, ref } from "vue";

import {
  createStarterProject,
  listStarterTracks,
  type Project,
  type StarterTrack,
} from "../lib/api";
import { useAuthStore } from "../stores/auth";
import { useProjectsStore } from "../stores/projects";

const MUSICAL_KEYS = [
  "C major",
  "A minor",
  "G major",
  "E minor",
  "D major",
  "B minor",
  "F major",
  "D minor",
  "A major",
  "F# minor",
  "E major",
  "C# minor",
  "Bb major",
  "G minor",
  "Eb major",
  "C minor",
];

const TIME_SIGNATURES = ["4/4", "3/4", "6/8", "5/4", "7/8"];

const store = useProjectsStore();

const emit = defineEmits<{
  (e: "open-project", projectId: string, autoplay?: boolean): void;
}>();

const starters = ref<StarterTrack[]>([]);

onMounted(() => {
  void listStarterTracks()
    .then((items) => {
      starters.value = items;
    })
    .catch(() => {
      starters.value = [];
    });
});

function projectForStarter(starter: StarterTrack): Project | undefined {
  return store.projects.find((project) => project.title === starter.title);
}

async function playStarter(starter: StarterTrack): Promise<void> {
  const existing = projectForStarter(starter);
  if (existing) {
    emit("open-project", existing.id, true);
    return;
  }
  const auth = useAuthStore();
  if (!auth.accessToken) return;
  const created = await createStarterProject(auth.accessToken, starter.id);
  store.projects = [created, ...store.projects];
  emit("open-project", created.id, true);
}

const newProject = reactive({
  title: "",
  bpm: 120,
  key: "C major",
  time_signature: "4/4",
});

const editingId = ref<string | null>(null);
const editDraft = reactive({
  title: "",
  bpm: 120,
  key: "C major",
  time_signature: "4/4",
});

async function handleCreate(): Promise<void> {
  const created = await store.createProject({
    title: newProject.title.trim(),
    bpm: Number(newProject.bpm),
    key: newProject.key,
    time_signature: newProject.time_signature,
  });
  if (created) {
    newProject.title = "";
    newProject.bpm = 120;
    newProject.key = "C major";
    newProject.time_signature = "4/4";
  }
}

function startEdit(project: Project): void {
  editingId.value = project.id;
  editDraft.title = project.title;
  editDraft.bpm = project.bpm;
  editDraft.key = project.key;
  editDraft.time_signature = project.time_signature;
}

function cancelEdit(): void {
  editingId.value = null;
}

async function handleSaveEdit(projectId: string): Promise<void> {
  const updated = await store.updateProject(projectId, {
    title: editDraft.title.trim(),
    bpm: Number(editDraft.bpm),
    key: editDraft.key,
    time_signature: editDraft.time_signature,
  });
  if (updated) {
    editingId.value = null;
  }
}

async function handleDelete(projectId: string): Promise<void> {
  if (editingId.value === projectId) {
    editingId.value = null;
  }
  await store.deleteProject(projectId);
}
</script>

<template>
  <section class="workspace">
    <div class="hero card">
      <p class="eyebrow">Start in seconds</p>
      <h2>Play a starter track, then make it yours.</h2>
      <p class="muted">
        Musicly opens with three arranged sketches. Hit Play to hear Tone.js playback immediately,
        then edit drums, piano roll notes, and harmony with the built-in theory tools.
      </p>
    </div>

    <div v-if="starters.length > 0" class="starter-grid">
      <article v-for="starter in starters" :key="starter.id" class="card starter-card">
        <p class="eyebrow">{{ starter.key }} · {{ starter.bpm }} BPM</p>
        <h3>{{ starter.title }}</h3>
        <p class="muted">{{ starter.blurb }}</p>
        <div class="item-actions">
          <button type="button" class="btn primary" @click="playStarter(starter)">Play</button>
          <button
            type="button"
            class="btn secondary"
            @click="
              projectForStarter(starter)
                ? emit('open-project', projectForStarter(starter)!.id)
                : playStarter(starter)
            "
          >
            Open
          </button>
        </div>
      </article>
    </div>

    <div class="card">
      <h2>New project</h2>
      <form class="project-form" @submit.prevent="handleCreate">
        <label class="field title-field">
          <span>Title</span>
          <input
            v-model="newProject.title"
            type="text"
            placeholder="Late Night Chord Sketch"
            maxlength="120"
            required
          />
        </label>

        <label class="field">
          <span>BPM</span>
          <input v-model.number="newProject.bpm" type="number" min="20" max="300" required />
        </label>

        <label class="field">
          <span>Key</span>
          <select v-model="newProject.key">
            <option v-for="musicalKey in MUSICAL_KEYS" :key="musicalKey" :value="musicalKey">
              {{ musicalKey }}
            </option>
          </select>
        </label>

        <label class="field">
          <span>Time</span>
          <select v-model="newProject.time_signature">
            <option v-for="sig in TIME_SIGNATURES" :key="sig" :value="sig">
              {{ sig }}
            </option>
          </select>
        </label>

        <button type="submit" class="btn primary submit-btn" :disabled="store.saving">
          Create project
        </button>
      </form>
    </div>

    <p v-if="store.error" class="feedback error" role="alert">
      {{ store.error }}
    </p>

    <div class="card">
      <div class="list-header">
        <h2>Your projects</h2>
        <button
          type="button"
          class="btn ghost"
          :disabled="store.loading"
          @click="store.fetchProjects()"
        >
          {{ store.loading ? "Refreshing…" : "Refresh" }}
        </button>
      </div>

      <p v-if="store.loading && store.projects.length === 0" class="muted">Loading projects…</p>
      <p v-else-if="store.projects.length === 0" class="muted">
        No projects yet. Create your first sketch above.
      </p>

      <ul v-else class="project-list">
        <li v-for="project in store.projects" :key="project.id" class="project-item">
          <form
            v-if="editingId === project.id"
            class="project-form edit-form"
            @submit.prevent="handleSaveEdit(project.id)"
          >
            <label class="field title-field">
              <span>Title</span>
              <input v-model="editDraft.title" type="text" maxlength="120" required />
            </label>
            <label class="field">
              <span>BPM</span>
              <input v-model.number="editDraft.bpm" type="number" min="20" max="300" required />
            </label>
            <label class="field">
              <span>Key</span>
              <select v-model="editDraft.key">
                <option v-for="musicalKey in MUSICAL_KEYS" :key="musicalKey" :value="musicalKey">
                  {{ musicalKey }}
                </option>
              </select>
            </label>
            <label class="field">
              <span>Time</span>
              <select v-model="editDraft.time_signature">
                <option v-for="sig in TIME_SIGNATURES" :key="sig" :value="sig">
                  {{ sig }}
                </option>
              </select>
            </label>
            <div class="item-actions">
              <button type="submit" class="btn primary" :disabled="store.saving">Save</button>
              <button type="button" class="btn ghost" @click="cancelEdit">Cancel</button>
            </div>
          </form>

          <div v-else class="project-row">
            <div>
              <h3>{{ project.title }}</h3>
              <p class="meta">
                {{ project.bpm }} BPM · {{ project.key }} · {{ project.time_signature }}
              </p>
            </div>
            <div class="item-actions">
              <button
                type="button"
                class="btn primary"
                @click="emit('open-project', project.id, true)"
              >
                Play
              </button>
              <button type="button" class="btn secondary" @click="emit('open-project', project.id)">
                Open Studio
              </button>
              <button type="button" class="btn secondary" @click="startEdit(project)">Edit</button>
              <button
                type="button"
                class="btn danger"
                :disabled="store.saving"
                @click="handleDelete(project.id)"
              >
                Delete
              </button>
            </div>
          </div>
        </li>
      </ul>
    </div>
  </section>
</template>

<style scoped>
.workspace {
  display: grid;
  gap: 1.25rem;
}

.hero h2,
.starter-card h3 {
  margin: 0.2rem 0 0.45rem;
}

.eyebrow {
  margin: 0;
  color: var(--daw-teal);
  font-size: 0.75rem;
  letter-spacing: 0.08em;
  text-transform: uppercase;
}

.starter-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
  gap: 0.9rem;
}

.starter-card {
  display: grid;
  gap: 0.55rem;
  align-content: start;
}

h2 {
  margin: 0 0 1rem;
  font-size: 1.1rem;
}

.list-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 1rem;
}

.list-header h2 {
  margin: 0;
}

.project-form {
  display: grid;
  grid-template-columns: minmax(180px, 2fr) 92px 130px 92px auto;
  gap: 0.75rem;
  align-items: end;
}

.submit-btn {
  height: 38px;
}

.project-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: grid;
  gap: 0.75rem;
}

.project-item {
  padding: 0.9rem 1rem;
  border: 1px solid #242936;
  border-radius: 8px;
  background: #10141d;
}

.project-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 1rem;
  flex-wrap: wrap;
}

.project-row h3 {
  margin: 0;
  font-size: 1rem;
}

.meta {
  margin: 0.25rem 0 0;
  font-size: 0.85rem;
  color: #9ba5b8;
}

.item-actions {
  display: flex;
  gap: 0.5rem;
}

@media (max-width: 720px) {
  .project-form {
    grid-template-columns: 1fr 1fr;
  }

  .title-field,
  .submit-btn {
    grid-column: 1 / -1;
  }

  .starter-grid {
    grid-template-columns: 1fr;
  }
}
</style>

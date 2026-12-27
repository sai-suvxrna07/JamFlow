import { defineStore } from "pinia";
import { ref } from "vue";

import {
  createProject as apiCreateProject,
  deleteProject as apiDeleteProject,
  listProjects as apiListProjects,
  seedStarterProjects as apiSeedStarterProjects,
  updateProject as apiUpdateProject,
  type Project,
  type ProjectCreateInput,
  type ProjectUpdateInput,
} from "../lib/api";
import { useAuthStore } from "./auth";

export const useProjectsStore = defineStore("projects", () => {
  const projects = ref<Project[]>([]);
  const loading = ref(false);
  const saving = ref(false);
  const error = ref<string | null>(null);

  function requireToken(): string {
    const auth = useAuthStore();
    if (!auth.isAuthenticated) {
      throw new Error("You must be signed in to manage projects.");
    }
    return auth.accessToken ?? "";
  }

  async function fetchProjects(): Promise<void> {
    loading.value = true;
    error.value = null;
    try {
      const token = requireToken();
      const listed = await apiListProjects(token);
      projects.value = listed.length === 0 ? await apiSeedStarterProjects(token) : listed;
    } catch (err) {
      error.value = err instanceof Error ? err.message : "Failed to load projects.";
    } finally {
      loading.value = false;
    }
  }

  async function createProject(payload: ProjectCreateInput): Promise<Project | null> {
    saving.value = true;
    error.value = null;
    try {
      const token = requireToken();
      const created = await apiCreateProject(token, payload);
      projects.value = [created, ...projects.value];
      return created;
    } catch (err) {
      error.value = err instanceof Error ? err.message : "Failed to create project.";
      return null;
    } finally {
      saving.value = false;
    }
  }

  async function updateProject(
    projectId: string,
    payload: ProjectUpdateInput,
  ): Promise<Project | null> {
    saving.value = true;
    error.value = null;
    try {
      const token = requireToken();
      const updated = await apiUpdateProject(token, projectId, payload);
      projects.value = projects.value.map((project) =>
        project.id === projectId ? updated : project,
      );
      return updated;
    } catch (err) {
      error.value = err instanceof Error ? err.message : "Failed to update project.";
      return null;
    } finally {
      saving.value = false;
    }
  }

  async function deleteProject(projectId: string): Promise<boolean> {
    saving.value = true;
    error.value = null;
    try {
      const token = requireToken();
      await apiDeleteProject(token, projectId);
      projects.value = projects.value.filter((project) => project.id !== projectId);
      return true;
    } catch (err) {
      error.value = err instanceof Error ? err.message : "Failed to delete project.";
      return false;
    } finally {
      saving.value = false;
    }
  }

  function reset(): void {
    projects.value = [];
    error.value = null;
    loading.value = false;
    saving.value = false;
  }

  return {
    projects,
    loading,
    saving,
    error,
    fetchProjects,
    createProject,
    updateProject,
    deleteProject,
    reset,
  };
});

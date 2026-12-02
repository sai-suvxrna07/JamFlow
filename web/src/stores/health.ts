import { defineStore } from "pinia";
import { ref } from "vue";

export type HealthStatus = "idle" | "loading" | "ok" | "error";

const DEFAULT_API_URL = "http://localhost:8000";

export const useHealthStore = defineStore("health", () => {
  const status = ref<HealthStatus>("idle");
  const service = ref<string | null>(null);
  const errorMessage = ref<string | null>(null);

  const apiBaseUrl = (import.meta.env.VITE_API_URL || DEFAULT_API_URL).replace(/\/+$/, "");

  async function checkHealth(): Promise<void> {
    status.value = "loading";
    errorMessage.value = null;

    try {
      const response = await fetch(`${apiBaseUrl}/healthz`);
      if (!response.ok) {
        throw new Error(`HTTP ${response.status}`);
      }
      const data = (await response.json()) as { status?: string; service?: string };
      if (data.status !== "ok") {
        throw new Error("Unexpected health payload");
      }
      status.value = "ok";
      service.value = data.service ?? "musico-api";
    } catch (err) {
      status.value = "error";
      service.value = null;
      errorMessage.value = err instanceof Error ? err.message : "Unable to reach API";
    }
  }

  return {
    apiBaseUrl,
    status,
    service,
    errorMessage,
    checkHealth,
  };
});

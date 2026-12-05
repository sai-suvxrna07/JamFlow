import { defineStore } from "pinia";
import { ref } from "vue";

export type HealthStatus = "idle" | "loading" | "ok" | "error";

const DEFAULT_API_URL = "http://localhost:8000";
export const HEALTH_CHECK_TIMEOUT_MS = 12_000;

export const useHealthStore = defineStore("health", () => {
  const status = ref<HealthStatus>("idle");
  const service = ref<string | null>(null);
  const errorMessage = ref<string | null>(null);

  const apiBaseUrl = (import.meta.env.VITE_API_URL || DEFAULT_API_URL).replace(/\/+$/, "");

  async function checkHealth(): Promise<void> {
    status.value = "loading";
    errorMessage.value = null;

    const controller = new AbortController();
    const timeoutId = globalThis.setTimeout(() => controller.abort(), HEALTH_CHECK_TIMEOUT_MS);

    try {
      const response = await fetch(`${apiBaseUrl}/healthz`, { signal: controller.signal });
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
      if (err instanceof DOMException && err.name === "AbortError") {
        errorMessage.value = "API health check timed out (server may be cold-starting).";
      } else {
        errorMessage.value = err instanceof Error ? err.message : "Unable to reach API";
      }
    } finally {
      globalThis.clearTimeout(timeoutId);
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

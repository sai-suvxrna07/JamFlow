import { createPinia, setActivePinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { HEALTH_CHECK_TIMEOUT_MS, useHealthStore } from "../stores/health";

describe("health store", () => {
  beforeEach(() => {
    setActivePinia(createPinia());
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.useRealTimers();
  });

  it("marks API online when /healthz returns ok", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        new Response(JSON.stringify({ status: "ok", service: "musico-api" }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        }),
      ),
    );

    const health = useHealthStore();
    await health.checkHealth();
    expect(health.status).toBe("ok");
    expect(health.service).toBe("musico-api");
  });

  it("aborts a hung health check after the cold-start timeout", async () => {
    vi.useFakeTimers();
    vi.stubGlobal(
      "fetch",
      vi.fn((_url: string, init?: RequestInit) => {
        return new Promise((_resolve, reject) => {
          const signal = init?.signal;
          if (!signal) return;
          signal.addEventListener("abort", () => {
            reject(new DOMException("The operation was aborted.", "AbortError"));
          });
        });
      }),
    );

    const health = useHealthStore();
    const pending = health.checkHealth();
    await vi.advanceTimersByTimeAsync(HEALTH_CHECK_TIMEOUT_MS);
    await pending;

    expect(health.status).toBe("error");
    expect(health.errorMessage).toMatch(/timed out/i);
  });
});

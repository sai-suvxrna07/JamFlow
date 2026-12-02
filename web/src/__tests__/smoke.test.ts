import { createPinia, setActivePinia } from "pinia";
import { beforeEach, describe, expect, it } from "vitest";

import { useHealthStore } from "../stores/health";

describe("health store", () => {
  beforeEach(() => {
    setActivePinia(createPinia());
  });

  it("starts in idle state with default API base URL", () => {
    const store = useHealthStore();
    expect(store.status).toBe("idle");
    expect(store.apiBaseUrl).toMatch(/^https?:\/\//);
  });
});

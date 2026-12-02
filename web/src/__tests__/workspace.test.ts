import { createPinia, setActivePinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { useWorkspaceStore } from "../stores/workspace";

function createMemoryStorage(): Storage {
  const map = new Map<string, string>();
  return {
    get length() {
      return map.size;
    },
    clear() {
      map.clear();
    },
    getItem(key: string) {
      return map.get(key) ?? null;
    },
    key(index: number) {
      return Array.from(map.keys())[index] ?? null;
    },
    removeItem(key: string) {
      map.delete(key);
    },
    setItem(key: string, value: string) {
      map.set(key, String(value));
    },
  };
}

describe("workspace store (DAW Phase 1)", () => {
  const originalWindow = globalThis.window;

  beforeEach(() => {
    setActivePinia(createPinia());
    Object.defineProperty(globalThis, "window", {
      configurable: true,
      writable: true,
      value: { localStorage: createMemoryStorage() },
    });
  });

  afterEach(() => {
    if (originalWindow === undefined) {
      Reflect.deleteProperty(globalThis, "window");
    } else {
      Object.defineProperty(globalThis, "window", {
        configurable: true,
        writable: true,
        value: originalWindow,
      });
    }
  });

  it("applies layout presets and serializes cleanly", () => {
    const ws = useWorkspaceStore();
    ws.hydrate("proj-1");
    expect(ws.preset).toBe("arrangement");
    expect(ws.leftDrawerOpen).toBe(true);

    ws.applyPreset("mixing");
    expect(ws.preset).toBe("mixing");
    expect(ws.leftDrawerOpen).toBe(false);
    expect(ws.activeTabs.bottom).toBe("mixer");

    const snap = ws.serialize();
    expect(snap.preset).toBe("mixing");
    expect(snap.version).toBe(1);
    expect(snap.dockGroups.bottom).toContain("mixer");
  });

  it("moves panels across dock zones, toggles visibility, clamps resizes, and restores from server/localStorage", () => {
    const ws = useWorkspaceStore();
    ws.hydrate("proj-2");

    ws.movePanel("aiStudio", "bottom");
    expect(ws.dockGroups.bottom).toContain("aiStudio");
    expect(ws.dockGroups.rightTop).not.toContain("aiStudio");
    expect(ws.activeTabs.bottom).toBe("aiStudio");

    ws.setLeftDrawerWidth(999);
    expect(ws.leftDrawerWidth).toBe(420);
    ws.setLeftDrawerWidth(50);
    expect(ws.leftDrawerWidth).toBe(180);

    ws.setSplitRatio(95);
    expect(ws.splitRatio).toBe(78);
    ws.setRightSplitRatio(10);
    expect(ws.rightSplitRatio).toBe(42);

    ws.toggleMaximize("playlist");
    expect(ws.maximizedPanel).toBe("playlist");
    ws.toggleMaximize("playlist");
    expect(ws.maximizedPanel).toBeNull();

    const saved = ws.serialize();

    // Hydrating fresh store from server workspace_json restores exact state
    setActivePinia(createPinia());
    const wsReload = useWorkspaceStore();
    wsReload.hydrate("proj-2", saved as unknown as Record<string, unknown>);
    expect(wsReload.dockGroups.bottom).toContain("aiStudio");
    expect(wsReload.leftDrawerWidth).toBe(180);
    expect(wsReload.splitRatio).toBe(78);
    expect(wsReload.rightSplitRatio).toBe(42);

    // Hydrating with null server JSON falls back to localStorage
    setActivePinia(createPinia());
    const wsLocal = useWorkspaceStore();
    wsLocal.hydrate("proj-2", null);
    expect(wsLocal.dockGroups.bottom).toContain("aiStudio");
    expect(wsLocal.leftDrawerWidth).toBe(180);
  });
});

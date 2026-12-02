import { defineStore } from "pinia";
import { ref } from "vue";

export type WorkspacePanelId =
  "browser" | "playlist" | "channelRack" | "pianoRoll" | "mixer" | "aiStudio";

export type DockZone = "mainTop" | "rightTop" | "bottom";

export type WorkspacePresetId = "arrangement" | "beatMaker" | "mixing" | "aiCoWrite" | "custom";

export type SnapGridValue = "line" | "1/4" | "1/8" | "1/16" | "1/32" | "triplet" | "none";

export interface WorkspaceLayoutSnapshot {
  version: 1;
  preset: WorkspacePresetId;
  leftDrawerOpen: boolean;
  leftDrawerWidth: number;
  splitRatio: number;
  rightSplitRatio: number;
  dockGroups: Record<DockZone, WorkspacePanelId[]>;
  activeTabs: Record<DockZone, WorkspacePanelId | null>;
  visiblePanels: Record<WorkspacePanelId, boolean>;
  maximizedPanel: WorkspacePanelId | null;
  snapGrid: SnapGridValue;
}

export const PANEL_META: Record<
  WorkspacePanelId,
  { label: string; shortLabel: string; shortcut: string; accent: string }
> = {
  browser: { label: "Browser", shortLabel: "Browser", shortcut: "F8", accent: "var(--daw-sky)" },
  playlist: {
    label: "Playlist",
    shortLabel: "Playlist",
    shortcut: "F5",
    accent: "var(--daw-teal)",
  },
  channelRack: {
    label: "Channel Rack",
    shortLabel: "Rack",
    shortcut: "F6",
    accent: "var(--daw-amber)",
  },
  pianoRoll: {
    label: "Piano Roll",
    shortLabel: "Piano Roll",
    shortcut: "F7",
    accent: "var(--daw-lime)",
  },
  mixer: { label: "Mixer", shortLabel: "Mixer", shortcut: "F9", accent: "var(--daw-coral)" },
  aiStudio: {
    label: "AI Studio",
    shortLabel: "AI Studio",
    shortcut: "F10",
    accent: "var(--daw-violet)",
  },
};

const ALL_DOCK_PANELS: WorkspacePanelId[] = [
  "playlist",
  "channelRack",
  "pianoRoll",
  "mixer",
  "aiStudio",
];

function clamp(value: number, min: number, max: number): number {
  return Math.max(min, Math.min(max, value));
}

export function buildPresetLayout(
  preset: Exclude<WorkspacePresetId, "custom">,
): WorkspaceLayoutSnapshot {
  if (preset === "beatMaker") {
    return {
      version: 1,
      preset,
      leftDrawerOpen: true,
      leftDrawerWidth: 240,
      splitRatio: 54,
      rightSplitRatio: 64,
      dockGroups: {
        mainTop: ["channelRack", "playlist"],
        rightTop: ["aiStudio"],
        bottom: ["pianoRoll", "mixer"],
      },
      activeTabs: {
        mainTop: "channelRack",
        rightTop: "aiStudio",
        bottom: "pianoRoll",
      },
      visiblePanels: {
        browser: true,
        playlist: true,
        channelRack: true,
        pianoRoll: true,
        mixer: true,
        aiStudio: true,
      },
      maximizedPanel: null,
      snapGrid: "1/16",
    };
  }

  if (preset === "mixing") {
    return {
      version: 1,
      preset,
      leftDrawerOpen: false,
      leftDrawerWidth: 230,
      splitRatio: 46,
      rightSplitRatio: 70,
      dockGroups: {
        mainTop: ["playlist", "channelRack"],
        rightTop: ["aiStudio"],
        bottom: ["mixer", "pianoRoll"],
      },
      activeTabs: {
        mainTop: "playlist",
        rightTop: "aiStudio",
        bottom: "mixer",
      },
      visiblePanels: {
        browser: false,
        playlist: true,
        channelRack: true,
        pianoRoll: true,
        mixer: true,
        aiStudio: true,
      },
      maximizedPanel: null,
      snapGrid: "1/4",
    };
  }

  if (preset === "aiCoWrite") {
    return {
      version: 1,
      preset,
      leftDrawerOpen: false,
      leftDrawerWidth: 230,
      splitRatio: 56,
      rightSplitRatio: 52,
      dockGroups: {
        mainTop: ["playlist", "channelRack"],
        rightTop: ["aiStudio"],
        bottom: ["pianoRoll", "mixer"],
      },
      activeTabs: {
        mainTop: "playlist",
        rightTop: "aiStudio",
        bottom: "pianoRoll",
      },
      visiblePanels: {
        browser: false,
        playlist: true,
        channelRack: true,
        pianoRoll: true,
        mixer: true,
        aiStudio: true,
      },
      maximizedPanel: null,
      snapGrid: "1/8",
    };
  }

  // Default: "arrangement"
  return {
    version: 1,
    preset: "arrangement",
    leftDrawerOpen: true,
    leftDrawerWidth: 230,
    splitRatio: 58,
    rightSplitRatio: 64,
    dockGroups: {
      mainTop: ["playlist", "channelRack"],
      rightTop: ["aiStudio"],
      bottom: ["pianoRoll", "mixer"],
    },
    activeTabs: {
      mainTop: "playlist",
      rightTop: "aiStudio",
      bottom: "pianoRoll",
    },
    visiblePanels: {
      browser: true,
      playlist: true,
      channelRack: true,
      pianoRoll: true,
      mixer: true,
      aiStudio: true,
    },
    maximizedPanel: null,
    snapGrid: "1/8",
  };
}

function localStorageKey(projectId: string): string {
  return `musico:workspace:v1:${projectId}`;
}

function isValidPanelId(value: unknown): value is WorkspacePanelId {
  return typeof value === "string" && value in PANEL_META;
}

function sanitizeLayout(raw: unknown): WorkspaceLayoutSnapshot | null {
  if (!raw || typeof raw !== "object") return null;
  const obj = raw as Record<string, unknown>;
  const base = buildPresetLayout("arrangement");

  const preset =
    obj.preset === "arrangement" ||
    obj.preset === "beatMaker" ||
    obj.preset === "mixing" ||
    obj.preset === "aiCoWrite" ||
    obj.preset === "custom"
      ? obj.preset
      : base.preset;

  const visiblePanels: Record<WorkspacePanelId, boolean> = { ...base.visiblePanels };
  if (obj.visiblePanels && typeof obj.visiblePanels === "object") {
    const vp = obj.visiblePanels as Record<string, unknown>;
    for (const key of Object.keys(PANEL_META) as WorkspacePanelId[]) {
      if (typeof vp[key] === "boolean") {
        visiblePanels[key] = vp[key];
      }
    }
  }

  const dockGroups: Record<DockZone, WorkspacePanelId[]> = {
    mainTop: [],
    rightTop: [],
    bottom: [],
  };
  const assigned = new Set<WorkspacePanelId>();
  if (obj.dockGroups && typeof obj.dockGroups === "object") {
    const dg = obj.dockGroups as Record<string, unknown>;
    for (const zone of ["mainTop", "rightTop", "bottom"] as DockZone[]) {
      const list = dg[zone];
      if (Array.isArray(list)) {
        for (const item of list) {
          if (isValidPanelId(item) && item !== "browser" && !assigned.has(item)) {
            dockGroups[zone].push(item);
            assigned.add(item);
          }
        }
      }
    }
  }
  for (const panel of ALL_DOCK_PANELS) {
    if (!assigned.has(panel)) {
      const defaultZone: DockZone =
        panel === "aiStudio"
          ? "rightTop"
          : panel === "pianoRoll" || panel === "mixer"
            ? "bottom"
            : "mainTop";
      dockGroups[defaultZone].push(panel);
    }
  }

  const activeTabs: Record<DockZone, WorkspacePanelId | null> = { ...base.activeTabs };
  if (obj.activeTabs && typeof obj.activeTabs === "object") {
    const at = obj.activeTabs as Record<string, unknown>;
    for (const zone of ["mainTop", "rightTop", "bottom"] as DockZone[]) {
      const candidate = at[zone];
      if (isValidPanelId(candidate) && dockGroups[zone].includes(candidate)) {
        activeTabs[zone] = candidate;
      } else {
        activeTabs[zone] = dockGroups[zone][0] ?? null;
      }
    }
  }

  const snapGrid: SnapGridValue =
    obj.snapGrid === "line" ||
    obj.snapGrid === "1/4" ||
    obj.snapGrid === "1/8" ||
    obj.snapGrid === "1/16" ||
    obj.snapGrid === "1/32" ||
    obj.snapGrid === "triplet" ||
    obj.snapGrid === "none"
      ? obj.snapGrid
      : base.snapGrid;

  const maximizedPanel =
    isValidPanelId(obj.maximizedPanel) && obj.maximizedPanel !== "browser"
      ? obj.maximizedPanel
      : null;

  return {
    version: 1,
    preset,
    leftDrawerOpen:
      typeof obj.leftDrawerOpen === "boolean" ? obj.leftDrawerOpen : visiblePanels.browser,
    leftDrawerWidth:
      typeof obj.leftDrawerWidth === "number"
        ? clamp(Math.round(obj.leftDrawerWidth), 180, 420)
        : base.leftDrawerWidth,
    splitRatio:
      typeof obj.splitRatio === "number"
        ? clamp(Math.round(obj.splitRatio), 25, 78)
        : base.splitRatio,
    rightSplitRatio:
      typeof obj.rightSplitRatio === "number"
        ? clamp(Math.round(obj.rightSplitRatio), 42, 82)
        : base.rightSplitRatio,
    dockGroups,
    activeTabs,
    visiblePanels,
    maximizedPanel,
    snapGrid,
  };
}

export const useWorkspaceStore = defineStore("workspace", () => {
  const initial = buildPresetLayout("arrangement");

  const activeProjectId = ref<string | null>(null);
  const preset = ref<WorkspacePresetId>(initial.preset);
  const leftDrawerOpen = ref<boolean>(initial.leftDrawerOpen);
  const leftDrawerWidth = ref<number>(initial.leftDrawerWidth);
  const splitRatio = ref<number>(initial.splitRatio);
  const rightSplitRatio = ref<number>(initial.rightSplitRatio);
  const dockGroups = ref<Record<DockZone, WorkspacePanelId[]>>(initial.dockGroups);
  const activeTabs = ref<Record<DockZone, WorkspacePanelId | null>>(initial.activeTabs);
  const visiblePanels = ref<Record<WorkspacePanelId, boolean>>(initial.visiblePanels);
  const maximizedPanel = ref<WorkspacePanelId | null>(initial.maximizedPanel);
  const snapGrid = ref<SnapGridValue>(initial.snapGrid);

  function serialize(): WorkspaceLayoutSnapshot {
    return {
      version: 1,
      preset: preset.value,
      leftDrawerOpen: leftDrawerOpen.value,
      leftDrawerWidth: leftDrawerWidth.value,
      splitRatio: splitRatio.value,
      rightSplitRatio: rightSplitRatio.value,
      dockGroups: {
        mainTop: [...dockGroups.value.mainTop],
        rightTop: [...dockGroups.value.rightTop],
        bottom: [...dockGroups.value.bottom],
      },
      activeTabs: { ...activeTabs.value },
      visiblePanels: { ...visiblePanels.value },
      maximizedPanel: maximizedPanel.value,
      snapGrid: snapGrid.value,
    };
  }

  function applySnapshot(snap: WorkspaceLayoutSnapshot): void {
    preset.value = snap.preset;
    leftDrawerOpen.value = snap.leftDrawerOpen;
    leftDrawerWidth.value = snap.leftDrawerWidth;
    splitRatio.value = snap.splitRatio;
    rightSplitRatio.value = snap.rightSplitRatio;
    dockGroups.value = {
      mainTop: [...snap.dockGroups.mainTop],
      rightTop: [...snap.dockGroups.rightTop],
      bottom: [...snap.dockGroups.bottom],
    };
    activeTabs.value = { ...snap.activeTabs };
    visiblePanels.value = { ...snap.visiblePanels };
    maximizedPanel.value = snap.maximizedPanel;
    snapGrid.value = snap.snapGrid;
  }

  function persistLocal(): void {
    if (!activeProjectId.value || typeof window === "undefined") return;
    try {
      window.localStorage.setItem(
        localStorageKey(activeProjectId.value),
        JSON.stringify(serialize()),
      );
    } catch {
      // Ignore storage quota errors in restricted browsing contexts.
    }
  }

  function hydrate(projectId: string, serverWorkspaceJson?: Record<string, unknown> | null): void {
    activeProjectId.value = projectId;
    const fromServer = sanitizeLayout(serverWorkspaceJson);
    if (fromServer) {
      applySnapshot(fromServer);
      persistLocal();
      return;
    }

    if (typeof window !== "undefined") {
      try {
        const raw = window.localStorage.getItem(localStorageKey(projectId));
        if (raw) {
          const fromLocal = sanitizeLayout(JSON.parse(raw));
          if (fromLocal) {
            applySnapshot(fromLocal);
            return;
          }
        }
      } catch {
        // Fall through to default preset.
      }
    }

    applySnapshot(buildPresetLayout("arrangement"));
  }

  function applyPreset(nextPreset: Exclude<WorkspacePresetId, "custom">): void {
    applySnapshot(buildPresetLayout(nextPreset));
    persistLocal();
  }

  function findPanelZone(panelId: WorkspacePanelId): DockZone | null {
    for (const zone of ["mainTop", "rightTop", "bottom"] as DockZone[]) {
      if (dockGroups.value[zone].includes(panelId)) {
        return zone;
      }
    }
    return null;
  }

  function visiblePanelsInZone(zone: DockZone): WorkspacePanelId[] {
    return dockGroups.value[zone].filter((id) => visiblePanels.value[id]);
  }

  function resolveActiveTab(zone: DockZone): WorkspacePanelId | null {
    const visible = visiblePanelsInZone(zone);
    if (visible.length === 0) return null;
    const current = activeTabs.value[zone];
    if (current && visible.includes(current)) {
      return current;
    }
    return visible[0] ?? null;
  }

  function togglePanel(panelId: WorkspacePanelId): void {
    if (panelId === "browser") {
      leftDrawerOpen.value = !leftDrawerOpen.value;
      visiblePanels.value = { ...visiblePanels.value, browser: leftDrawerOpen.value };
      preset.value = "custom";
      persistLocal();
      return;
    }

    const nextVisible = !visiblePanels.value[panelId];
    visiblePanels.value = { ...visiblePanels.value, [panelId]: nextVisible };
    const zone = findPanelZone(panelId);
    if (zone) {
      if (nextVisible) {
        activeTabs.value = { ...activeTabs.value, [zone]: panelId };
      } else {
        if (maximizedPanel.value === panelId) {
          maximizedPanel.value = null;
        }
        activeTabs.value = { ...activeTabs.value, [zone]: resolveActiveTab(zone) };
      }
    }
    preset.value = "custom";
    persistLocal();
  }

  function focusPanel(panelId: WorkspacePanelId): void {
    if (panelId === "browser") {
      leftDrawerOpen.value = true;
      visiblePanels.value = { ...visiblePanels.value, browser: true };
      persistLocal();
      return;
    }
    visiblePanels.value = { ...visiblePanels.value, [panelId]: true };
    const zone = findPanelZone(panelId);
    if (zone) {
      activeTabs.value = { ...activeTabs.value, [zone]: panelId };
    }
    if (maximizedPanel.value && maximizedPanel.value !== panelId) {
      maximizedPanel.value = panelId;
    }
    persistLocal();
  }

  function setActiveTab(zone: DockZone, panelId: WorkspacePanelId): void {
    if (!dockGroups.value[zone].includes(panelId)) return;
    visiblePanels.value = { ...visiblePanels.value, [panelId]: true };
    activeTabs.value = { ...activeTabs.value, [zone]: panelId };
    persistLocal();
  }

  function movePanel(panelId: WorkspacePanelId, targetZone: DockZone): void {
    if (panelId === "browser") return;
    const sourceZone = findPanelZone(panelId);
    if (!sourceZone || sourceZone === targetZone) return;

    const nextGroups: Record<DockZone, WorkspacePanelId[]> = {
      mainTop: dockGroups.value.mainTop.filter((id) => id !== panelId),
      rightTop: dockGroups.value.rightTop.filter((id) => id !== panelId),
      bottom: dockGroups.value.bottom.filter((id) => id !== panelId),
    };
    nextGroups[targetZone] = [...nextGroups[targetZone], panelId];
    dockGroups.value = nextGroups;
    visiblePanels.value = { ...visiblePanels.value, [panelId]: true };
    activeTabs.value = {
      ...activeTabs.value,
      [sourceZone]: resolveActiveTab(sourceZone),
      [targetZone]: panelId,
    };
    preset.value = "custom";
    persistLocal();
  }

  function toggleMaximize(panelId: WorkspacePanelId): void {
    if (panelId === "browser") return;
    maximizedPanel.value = maximizedPanel.value === panelId ? null : panelId;
    persistLocal();
  }

  function setLeftDrawerWidth(widthPx: number): void {
    leftDrawerWidth.value = clamp(Math.round(widthPx), 180, 420);
    preset.value = "custom";
    persistLocal();
  }

  function setSplitRatio(percent: number): void {
    splitRatio.value = clamp(Math.round(percent), 25, 78);
    preset.value = "custom";
    persistLocal();
  }

  function setRightSplitRatio(percent: number): void {
    rightSplitRatio.value = clamp(Math.round(percent), 42, 82);
    preset.value = "custom";
    persistLocal();
  }

  function setSnapGrid(next: SnapGridValue): void {
    snapGrid.value = next;
    persistLocal();
  }

  return {
    activeProjectId,
    preset,
    leftDrawerOpen,
    leftDrawerWidth,
    splitRatio,
    rightSplitRatio,
    dockGroups,
    activeTabs,
    visiblePanels,
    maximizedPanel,
    snapGrid,
    serialize,
    hydrate,
    persistLocal,
    applyPreset,
    visiblePanelsInZone,
    resolveActiveTab,
    togglePanel,
    focusPanel,
    setActiveTab,
    movePanel,
    toggleMaximize,
    setLeftDrawerWidth,
    setSplitRatio,
    setRightSplitRatio,
    setSnapGrid,
  };
});

import { defineStore } from "pinia";
import { computed, ref } from "vue";

export interface HistoryEntry<T> {
  label: string;
  snapshot: T;
  timestamp: number;
}

const MAX_HISTORY_DEPTH = 50;

function cloneSnapshot<T>(value: T): T {
  return JSON.parse(JSON.stringify(value)) as T;
}

export const useHistoryStore = defineStore("history", () => {
  const past = ref<Array<HistoryEntry<unknown>>>([]);
  const future = ref<Array<HistoryEntry<unknown>>>([]);

  const canUndo = computed(() => past.value.length > 0);
  const canRedo = computed(() => future.value.length > 0);
  const lastActionLabel = computed(() => past.value[past.value.length - 1]?.label ?? null);

  function push<T>(label: string, snapshot: T): void {
    const nextPast = [
      ...past.value,
      {
        label,
        snapshot: cloneSnapshot(snapshot),
        timestamp: Date.now(),
      },
    ];
    if (nextPast.length > MAX_HISTORY_DEPTH) {
      nextPast.shift();
    }
    past.value = nextPast;
    future.value = [];
  }

  function undo<T>(currentSnapshot: T): T | null {
    if (past.value.length === 0) return null;
    const entry = past.value[past.value.length - 1] as HistoryEntry<T>;
    past.value = past.value.slice(0, -1);
    future.value = [
      ...future.value,
      {
        label: entry.label,
        snapshot: cloneSnapshot(currentSnapshot),
        timestamp: Date.now(),
      },
    ];
    return cloneSnapshot(entry.snapshot);
  }

  function redo<T>(currentSnapshot: T): T | null {
    if (future.value.length === 0) return null;
    const entry = future.value[future.value.length - 1] as HistoryEntry<T>;
    future.value = future.value.slice(0, -1);
    past.value = [
      ...past.value,
      {
        label: entry.label,
        snapshot: cloneSnapshot(currentSnapshot),
        timestamp: Date.now(),
      },
    ];
    return cloneSnapshot(entry.snapshot);
  }

  function clear(): void {
    past.value = [];
    future.value = [];
  }

  return {
    past,
    future,
    canUndo,
    canRedo,
    lastActionLabel,
    push,
    undo,
    redo,
    clear,
  };
});

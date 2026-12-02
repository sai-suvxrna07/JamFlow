export interface DawShortcutHandlers {
  onTogglePlay: () => void;
  onTogglePlaybackMode: () => void;
  onToggleMetronome: () => void;
  onSave: () => void;
  onUndo: () => void;
  onRedo: () => void;
  onTogglePanel: (
    panel: "playlist" | "channelRack" | "pianoRoll" | "browser" | "mixer" | "aiStudio",
  ) => void;
}

export function isEditableTarget(target: EventTarget | null): boolean {
  if (!target || typeof target !== "object") return false;
  const el = target as HTMLElement;
  const tag = typeof el.tagName === "string" ? el.tagName.toUpperCase() : "";
  if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") {
    return true;
  }
  if (el.isContentEditable) {
    return true;
  }
  if (typeof el.closest === "function" && el.closest('[contenteditable="true"]')) {
    return true;
  }
  return false;
}

export function handleDawKeydown(event: KeyboardEvent, handlers: DawShortcutHandlers): boolean {
  const mod = event.ctrlKey || event.metaKey;
  const lower = event.key.toLowerCase();

  // Save works even when focused inside inputs (standard DAW/editor ergonomics).
  if (mod && !event.altKey && lower === "s") {
    event.preventDefault();
    handlers.onSave();
    return true;
  }

  // Never hijack typing inside text inputs, textareas, selects, or contenteditable fields.
  if (isEditableTarget(event.target)) {
    return false;
  }

  if (mod && !event.altKey && lower === "z") {
    event.preventDefault();
    if (event.shiftKey) {
      handlers.onRedo();
    } else {
      handlers.onUndo();
    }
    return true;
  }

  if (mod && !event.altKey && lower === "y") {
    event.preventDefault();
    handlers.onRedo();
    return true;
  }

  if (!mod && !event.altKey) {
    if (event.code === "Space" || event.key === " ") {
      event.preventDefault();
      handlers.onTogglePlay();
      return true;
    }
    if (lower === "l") {
      event.preventDefault();
      handlers.onTogglePlaybackMode();
      return true;
    }
    if (lower === "m") {
      event.preventDefault();
      handlers.onToggleMetronome();
      return true;
    }
    if (event.key === "F5") {
      event.preventDefault();
      handlers.onTogglePanel("playlist");
      return true;
    }
    if (event.key === "F6") {
      event.preventDefault();
      handlers.onTogglePanel("channelRack");
      return true;
    }
    if (event.key === "F7") {
      event.preventDefault();
      handlers.onTogglePanel("pianoRoll");
      return true;
    }
    if (event.key === "F8") {
      event.preventDefault();
      handlers.onTogglePanel("browser");
      return true;
    }
    if (event.key === "F9") {
      event.preventDefault();
      handlers.onTogglePanel("mixer");
      return true;
    }
    if (event.key === "F10") {
      event.preventDefault();
      handlers.onTogglePanel("aiStudio");
      return true;
    }
  }

  if (event.altKey && !mod && lower === "a") {
    event.preventDefault();
    handlers.onTogglePanel("aiStudio");
    return true;
  }

  return false;
}

export function attachDawShortcuts(handlers: DawShortcutHandlers): () => void {
  const listener = (event: KeyboardEvent) => {
    handleDawKeydown(event, handlers);
  };
  window.addEventListener("keydown", listener);
  return () => {
    window.removeEventListener("keydown", listener);
  };
}

import { createPinia, setActivePinia } from "pinia";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { handleDawKeydown, isEditableTarget, type DawShortcutHandlers } from "../lib/shortcuts";
import { useTimelineStore } from "../stores/timeline";

function makeKeyEvent(
  target: EventTarget,
  opts: {
    key: string;
    code?: string;
    ctrlKey?: boolean;
    metaKey?: boolean;
    shiftKey?: boolean;
    altKey?: boolean;
  },
): KeyboardEvent {
  return {
    key: opts.key,
    code: opts.code ?? "",
    ctrlKey: Boolean(opts.ctrlKey),
    metaKey: Boolean(opts.metaKey),
    shiftKey: Boolean(opts.shiftKey),
    altKey: Boolean(opts.altKey),
    target,
    preventDefault: vi.fn(),
  } as unknown as KeyboardEvent;
}

describe("history undo/redo & keyboard shortcuts (DAW Phase 1)", () => {
  beforeEach(() => {
    setActivePinia(createPinia());
  });

  it("undoes and redoes track, clip, MIDI note, and BPM edits cleanly", () => {
    const store = useTimelineStore();
    store.project = {
      id: "proj-undo",
      owner_id: "user-1",
      title: "Undo Beat",
      bpm: 120,
      key: "C major",
      time_signature: "4/4",
      created_at: "2026-12-01T00:00:00Z",
      updated_at: "2026-12-01T00:00:00Z",
    };

    expect(store.canUndo).toBe(false);
    expect(store.canRedo).toBe(false);

    const track = store.addTrack("midi", "Lead");
    expect(store.tracks).toHaveLength(1);
    expect(store.canUndo).toBe(true);

    const clipId = track.clips[0]!.id;
    const initialNoteCount = track.clips[0]!.midi_json?.length ?? 0;
    store.toggleMidiNote(clipId, 76, 1.5, 0.5, 0.9);
    expect(store.tracks[0]!.clips[0]!.midi_json).toHaveLength(initialNoteCount + 1);

    store.updateProjectBpm(136);
    expect(store.project.bpm).toBe(136);

    // Undo BPM
    expect(store.undo()).toBe(true);
    expect(store.project.bpm).toBe(120);
    expect(store.canRedo).toBe(true);

    // Undo MIDI note
    expect(store.undo()).toBe(true);
    expect(store.tracks[0]!.clips[0]!.midi_json).toHaveLength(initialNoteCount);

    // Undo Add track
    expect(store.undo()).toBe(true);
    expect(store.tracks).toHaveLength(0);
    expect(store.canUndo).toBe(false);

    // Redo all three
    expect(store.redo()).toBe(true);
    expect(store.tracks).toHaveLength(1);
    expect(store.redo()).toBe(true);
    expect(store.tracks[0]!.clips[0]!.midi_json).toHaveLength(initialNoteCount + 1);
    expect(store.redo()).toBe(true);
    expect(store.project.bpm).toBe(136);
    expect(store.canRedo).toBe(false);
  });

  it("dispatches global DAW shortcuts and never hijacks editable form inputs", () => {
    const handlers: DawShortcutHandlers = {
      onTogglePlay: vi.fn(),
      onTogglePlaybackMode: vi.fn(),
      onToggleMetronome: vi.fn(),
      onSave: vi.fn(),
      onUndo: vi.fn(),
      onRedo: vi.fn(),
      onTogglePanel: vi.fn(),
    };

    const divTarget = { tagName: "DIV", isContentEditable: false } as unknown as EventTarget;
    const inputTarget = { tagName: "INPUT", isContentEditable: false } as unknown as EventTarget;
    const textareaTarget = {
      tagName: "TEXTAREA",
      isContentEditable: false,
    } as unknown as EventTarget;
    const editableTarget = { tagName: "DIV", isContentEditable: true } as unknown as EventTarget;

    expect(isEditableTarget(divTarget)).toBe(false);
    expect(isEditableTarget(inputTarget)).toBe(true);
    expect(isEditableTarget(textareaTarget)).toBe(true);
    expect(isEditableTarget(editableTarget)).toBe(true);

    // Typing inside editable inputs is NOT hijacked by Space / Ctrl+Z / F5
    expect(handleDawKeydown(makeKeyEvent(inputTarget, { code: "Space", key: " " }), handlers)).toBe(
      false,
    );
    expect(handleDawKeydown(makeKeyEvent(inputTarget, { key: "z", ctrlKey: true }), handlers)).toBe(
      false,
    );
    expect(handleDawKeydown(makeKeyEvent(textareaTarget, { key: "F5" }), handlers)).toBe(false);
    expect(handlers.onTogglePlay).not.toHaveBeenCalled();
    expect(handlers.onUndo).not.toHaveBeenCalled();
    expect(handlers.onTogglePanel).not.toHaveBeenCalled();

    // Ctrl+S still saves even inside inputs
    expect(handleDawKeydown(makeKeyEvent(inputTarget, { key: "s", ctrlKey: true }), handlers)).toBe(
      true,
    );
    expect(handlers.onSave).toHaveBeenCalledTimes(1);

    // Outside inputs, all DAW shortcuts fire
    expect(handleDawKeydown(makeKeyEvent(divTarget, { code: "Space", key: " " }), handlers)).toBe(
      true,
    );
    expect(handlers.onTogglePlay).toHaveBeenCalledTimes(1);

    expect(handleDawKeydown(makeKeyEvent(divTarget, { key: "l" }), handlers)).toBe(true);
    expect(handlers.onTogglePlaybackMode).toHaveBeenCalledTimes(1);

    expect(handleDawKeydown(makeKeyEvent(divTarget, { key: "m" }), handlers)).toBe(true);
    expect(handlers.onToggleMetronome).toHaveBeenCalledTimes(1);

    expect(handleDawKeydown(makeKeyEvent(divTarget, { key: "z", ctrlKey: true }), handlers)).toBe(
      true,
    );
    expect(handlers.onUndo).toHaveBeenCalledTimes(1);

    expect(
      handleDawKeydown(
        makeKeyEvent(divTarget, { key: "z", ctrlKey: true, shiftKey: true }),
        handlers,
      ),
    ).toBe(true);
    expect(handlers.onRedo).toHaveBeenCalledTimes(1);

    expect(handleDawKeydown(makeKeyEvent(divTarget, { key: "F9" }), handlers)).toBe(true);
    expect(handlers.onTogglePanel).toHaveBeenCalledWith("mixer");

    expect(handleDawKeydown(makeKeyEvent(divTarget, { key: "a", altKey: true }), handlers)).toBe(
      true,
    );
    expect(handlers.onTogglePanel).toHaveBeenCalledWith("aiStudio");
  });
});

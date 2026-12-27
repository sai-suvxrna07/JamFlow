<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from "vue";

import type { Clip, MidiNote } from "../lib/api";
import {
  beatToX,
  floorBeat,
  getScalePitchClasses,
  hitTestNote,
  isBlackKey,
  isPitchInScale,
  MAX_MIDI_PITCH,
  midiToLabel,
  MIN_MIDI_PITCH,
  pitchToY,
  selectNotesInRect,
  snapBeat,
  TOTAL_PIANO_ROWS,
  xToBeat,
  yToPitch,
} from "../lib/audio/pianoRollUtils";
import { useDawStore } from "../stores/daw";
import { useTimelineStore } from "../stores/timeline";

const props = defineProps<{
  clip?: Clip | null;
}>();

const emit = defineEmits<{
  (
    e: "toggle-note",
    payload: { pitch: number; start: number; duration: number; velocity: number },
  ): void;
  (e: "update-notes", notes: MidiNote[]): void;
}>();

const daw = useDawStore();
const timeline = useTimelineStore();

type RollTool = "draw" | "select" | "erase";

const tool = ref<RollTool>("draw");
const gridSnap = ref<number>(0.25); // 1/16 default
const defaultNoteLength = ref<number>(0.5); // 1/8 default
const pxPerBeat = ref<number>(88);
const rowHeight = ref<number>(16);
const scaleHighlight = ref<boolean>(true);
const showGhosts = ref<boolean>(true);
const selectedIndices = ref<Set<number>>(new Set());
const clipboard = ref<MidiNote[]>([]);

const scrollContainerRef = ref<HTMLElement | null>(null);
const gridCanvasRef = ref<HTMLCanvasElement | null>(null);
const velocityCanvasRef = ref<HTMLCanvasElement | null>(null);
const playheadOverlayRef = ref<HTMLElement | null>(null);
let playheadRafId: number | null = null;

const isLegacyClipMode = computed(() => Boolean(props.clip));

const activeChannel = computed(() => daw.selectedChannel);
const activePattern = computed(() => daw.activePattern);

const totalBeats = computed(() => {
  if (props.clip) {
    return Math.max(4, props.clip.length_beats);
  }
  const patBeats = activePattern.value?.length_beats ?? 4;
  return Math.max(8, Math.ceil(patBeats / 4) * 4);
});

const canvasWidth = computed(() => Math.max(640, Math.round(totalBeats.value * pxPerBeat.value)));
const canvasHeight = computed(() => TOTAL_PIANO_ROWS * rowHeight.value);
const velocityHeight = 68;

const notes = computed<MidiNote[]>(() => {
  if (props.clip) {
    return props.clip.midi_json ?? [];
  }
  if (!activeChannel.value) return [];
  return daw.getNotesForChannel(activeChannel.value.id);
});

const ghostNotes = computed<Array<MidiNote & { color: string }>>(() => {
  if (props.clip || !showGhosts.value || !activePattern.value || !activeChannel.value) {
    return [];
  }
  const out: Array<MidiNote & { color: string }> = [];
  for (const ch of daw.channels) {
    if (ch.id === activeChannel.value.id) continue;
    const chData = activePattern.value.channel_data[ch.id];
    if (!chData?.notes) continue;
    for (const n of chData.notes) {
      out.push({ ...n, color: ch.color });
    }
  }
  return out;
});

const projectKey = computed(() => timeline.project?.key ?? "C major");
const scalePitchClasses = computed(() => getScalePitchClasses(projectKey.value));

const accentColor = computed(() => activeChannel.value?.color ?? "#2dd4bf");

const pitchesDesc = Array.from({ length: TOTAL_PIANO_ROWS }, (_, i) => MAX_MIDI_PITCH - i);

// Interactive drag state
interface DragState {
  mode: "move" | "resize" | "marquee" | "draw" | "erase";
  startX: number;
  startY: number;
  currentX: number;
  currentY: number;
  originNotes: MidiNote[];
  anchorIndex: number;
  movedIndices: number[];
}

const dragState = ref<DragState | null>(null);
const velocityDragging = ref(false);

function commitNotes(nextNotes: MidiNote[], recordHistory = true): void {
  if (props.clip) {
    emit("update-notes", nextNotes);
    timeline.dirty = true;
    return;
  }
  if (!activeChannel.value) return;
  daw.setChannelNotes(activeChannel.value.id, nextNotes, recordHistory);
}

function auditionPitch(pitch: number): void {
  if (activeChannel.value) {
    daw.auditionChannel(activeChannel.value.id, pitch);
  }
}

function drawGrid(): void {
  const canvas = gridCanvasRef.value;
  if (!canvas) return;
  const ctx = canvas.getContext("2d");
  if (!ctx) return;

  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  const w = canvasWidth.value;
  const h = canvasHeight.value;
  if (canvas.width !== Math.round(w * dpr) || canvas.height !== Math.round(h * dpr)) {
    canvas.width = Math.round(w * dpr);
    canvas.height = Math.round(h * dpr);
  }
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

  const scaleSet = scalePitchClasses.value;
  const rh = rowHeight.value;
  const ppb = pxPerBeat.value;

  // 1. Pitch row backgrounds with scale highlighting
  for (let i = 0; i < TOTAL_PIANO_ROWS; i++) {
    const pitch = MAX_MIDI_PITCH - i;
    const y = i * rh;
    const black = isBlackKey(pitch);
    const inScale = isPitchInScale(pitch, scaleSet);

    if (scaleHighlight.value) {
      if (inScale) {
        ctx.fillStyle = black ? "#131926" : "#182030";
      } else {
        ctx.fillStyle = black ? "#0a0d14" : "#0e121b";
      }
    } else {
      ctx.fillStyle = black ? "#0d1119" : "#141925";
    }
    ctx.fillRect(0, y, w, rh);

    // Subtle horizontal divider; slightly brighter on C rows
    ctx.fillStyle = pitch % 12 === 0 ? "#283247" : "#171d2b";
    ctx.fillRect(0, y + rh - 1, w, 1);
  }

  // 2. Vertical beat/bar/subdivision lines
  const subStep = gridSnap.value > 0 ? gridSnap.value : 0.25;
  const totalSubSteps = Math.ceil(totalBeats.value / subStep);
  for (let s = 0; s <= totalSubSteps; s++) {
    const beat = Number((s * subStep).toFixed(4));
    const x = Math.round(beatToX(beat, ppb)) + 0.5;
    const isBar = Math.abs(beat % 4) < 0.001;
    const isBeat = Math.abs(beat % 1) < 0.001;
    ctx.beginPath();
    ctx.moveTo(x, 0);
    ctx.lineTo(x, h);
    ctx.strokeStyle = isBar ? "#36435e" : isBeat ? "#232c40" : "#161c29";
    ctx.lineWidth = isBar ? 1.2 : 1;
    ctx.stroke();
  }

  // 3. Pattern length boundary shade
  const patLen = activePattern.value?.length_beats ?? totalBeats.value;
  if (!props.clip && patLen < totalBeats.value) {
    const boundX = beatToX(patLen, ppb);
    ctx.fillStyle = "rgba(7, 9, 14, 0.45)";
    ctx.fillRect(boundX, 0, w - boundX, h);
    ctx.strokeStyle = "#f59e0b";
    ctx.lineWidth = 1.5;
    ctx.beginPath();
    ctx.moveTo(boundX, 0);
    ctx.lineTo(boundX, h);
    ctx.stroke();
  }

  // Viewport cull: after a dense AI apply, only paint notes near the scrolled region.
  const scroller = scrollContainerRef.value;
  const viewLeft = scroller ? Math.max(0, scroller.scrollLeft - ppb) : 0;
  const viewRight = scroller ? scroller.scrollLeft + scroller.clientWidth + ppb : w;
  const viewTop = scroller ? Math.max(0, scroller.scrollTop - rh) : 0;
  const viewBottom = scroller ? scroller.scrollTop + scroller.clientHeight + rh : h;

  // 4. Ghost notes from sibling channels
  for (const gn of ghostNotes.value) {
    const nx = beatToX(gn.start, ppb);
    const nw = Math.max(5, beatToX(gn.duration, ppb) - 1);
    if (nx + nw < viewLeft || nx > viewRight) continue;
    const ny = pitchToY(gn.pitch, rh) + 1;
    if (ny + rh < viewTop || ny > viewBottom) continue;
    ctx.fillStyle = "rgba(148, 163, 184, 0.22)";
    ctx.strokeStyle = "rgba(148, 163, 184, 0.4)";
    ctx.lineWidth = 1;
    ctx.fillRect(nx, ny, nw, Math.max(4, rh - 2));
    ctx.strokeRect(nx + 0.5, ny + 0.5, Math.max(3, nw - 1), Math.max(3, rh - 3));
  }

  // 5. Active channel notes
  const activeNotes = notes.value;
  for (let i = 0; i < activeNotes.length; i++) {
    const n = activeNotes[i]!;
    const nx = beatToX(n.start, ppb);
    const nw = Math.max(6, beatToX(n.duration, ppb) - 1);
    if (nx + nw < viewLeft || nx > viewRight) continue;
    const ny = pitchToY(n.pitch, rh) + 1;
    if (ny + rh < viewTop || ny > viewBottom) continue;
    const nh = Math.max(4, rh - 2);
    const isSel = selectedIndices.value.has(i);

    ctx.fillStyle = isSel ? "#5eead4" : accentColor.value;
    ctx.globalAlpha = 0.55 + Math.min(0.45, (n.velocity ?? 0.8) * 0.45);
    ctx.fillRect(nx, ny, nw, nh);
    ctx.globalAlpha = 1;

    ctx.strokeStyle = isSel ? "#f8fafc" : "#0b111a";
    ctx.lineWidth = isSel ? 1.5 : 1;
    ctx.strokeRect(nx + 0.5, ny + 0.5, Math.max(4, nw - 1), Math.max(3, nh - 1));

    // Right resize lip indicator
    if (nw >= 14) {
      ctx.fillStyle = "rgba(255, 255, 255, 0.35)";
      ctx.fillRect(nx + nw - 3, ny + 2, 2, Math.max(2, nh - 4));
    }

    // Note pitch label
    if (nw >= 28 && rh >= 13) {
      ctx.fillStyle = "#081018";
      ctx.font = "600 9px ui-monospace, SFMono-Regular, Menlo, monospace";
      ctx.fillText(midiToLabel(n.pitch), nx + 4, ny + nh - 3);
    }
  }

  // 6. Marquee selection box
  if (dragState.value?.mode === "marquee") {
    const rx = Math.min(dragState.value.startX, dragState.value.currentX);
    const ry = Math.min(dragState.value.startY, dragState.value.currentY);
    const rw = Math.abs(dragState.value.currentX - dragState.value.startX);
    const rhBox = Math.abs(dragState.value.currentY - dragState.value.startY);
    ctx.fillStyle = "rgba(45, 212, 191, 0.16)";
    ctx.strokeStyle = "#2dd4bf";
    ctx.lineWidth = 1;
    ctx.fillRect(rx, ry, rw, rhBox);
    ctx.strokeRect(rx + 0.5, ry + 0.5, rw, rhBox);
  }

  // Playhead is a DOM overlay updated via rAF — never redraw the full grid for it.
}

function drawVelocityLane(): void {
  const canvas = velocityCanvasRef.value;
  if (!canvas) return;
  const ctx = canvas.getContext("2d");
  if (!ctx) return;

  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  const w = canvasWidth.value;
  const h = velocityHeight;
  if (canvas.width !== Math.round(w * dpr) || canvas.height !== Math.round(h * dpr)) {
    canvas.width = Math.round(w * dpr);
    canvas.height = Math.round(h * dpr);
  }
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

  ctx.fillStyle = "#0b0f17";
  ctx.fillRect(0, 0, w, h);

  // Horizontal reference lines (50%, 100%)
  ctx.strokeStyle = "#192030";
  ctx.lineWidth = 1;
  ctx.beginPath();
  ctx.moveTo(0, h * 0.5);
  ctx.lineTo(w, h * 0.5);
  ctx.stroke();

  const ppb = pxPerBeat.value;
  for (let b = 0; b <= totalBeats.value; b++) {
    const x = Math.round(beatToX(b, ppb)) + 0.5;
    ctx.strokeStyle = b % 4 === 0 ? "#2a354d" : "#151b28";
    ctx.beginPath();
    ctx.moveTo(x, 0);
    ctx.lineTo(x, h);
    ctx.stroke();
  }

  // Velocity stalks for each note (cull to horizontal viewport)
  const scroller = scrollContainerRef.value;
  const viewLeft = scroller ? Math.max(0, scroller.scrollLeft - ppb) : 0;
  const viewRight = scroller ? scroller.scrollLeft + scroller.clientWidth + ppb : w;
  const activeNotes = notes.value;
  for (let i = 0; i < activeNotes.length; i++) {
    const n = activeNotes[i]!;
    const x = beatToX(n.start, ppb);
    if (x < viewLeft || x > viewRight) continue;
    const barW = Math.max(6, Math.min(16, beatToX(n.duration, ppb) * 0.4));
    const vel = Math.max(0.05, Math.min(1, n.velocity ?? 0.8));
    const barH = Math.max(4, vel * (h - 10));
    const y = h - barH;
    const isSel = selectedIndices.value.has(i);

    ctx.fillStyle = isSel ? "#5eead4" : accentColor.value;
    ctx.fillRect(x + 1, y, barW, barH);
    ctx.fillStyle = "#f8fafc";
    ctx.fillRect(x + 1, y, barW, 2);
  }
}

function redrawAll(): void {
  drawGrid();
  drawVelocityLane();
  syncPlayheadOverlay();
}

function syncPlayheadOverlay(): void {
  const el = playheadOverlayRef.value;
  if (!el) return;
  const playBeat = daw.isPlayingDaw ? daw.getLivePlayheadBeat() : timeline.playheadBeat;
  const visible = playBeat >= 0 && playBeat <= totalBeats.value;
  el.style.opacity = visible ? "1" : "0";
  if (!visible) return;
  const x = beatToX(playBeat, pxPerBeat.value);
  el.style.transform = `translate3d(${x}px, 0, 0)`;
}

function startPlayheadOverlayLoop(): void {
  if (typeof window === "undefined" || playheadRafId !== null) return;
  const tick = () => {
    syncPlayheadOverlay();
    if (daw.isPlayingDaw) {
      playheadRafId = window.requestAnimationFrame(tick);
    } else {
      playheadRafId = null;
      syncPlayheadOverlay();
    }
  };
  playheadRafId = window.requestAnimationFrame(tick);
}

function stopPlayheadOverlayLoop(): void {
  if (playheadRafId !== null && typeof window !== "undefined") {
    window.cancelAnimationFrame(playheadRafId);
    playheadRafId = null;
  }
  syncPlayheadOverlay();
}

function getCanvasCoords(canvas: HTMLCanvasElement, event: PointerEvent): { x: number; y: number } {
  const rect = canvas.getBoundingClientRect();
  return {
    x: Math.max(0, event.clientX - rect.left),
    y: Math.max(0, event.clientY - rect.top),
  };
}

function onGridPointerDown(event: PointerEvent): void {
  const canvas = gridCanvasRef.value;
  if (!canvas) return;
  canvas.setPointerCapture(event.pointerId);
  const { x, y } = getCanvasCoords(canvas, event);
  const currentNotes = notes.value;
  const hit = hitTestNote(currentNotes, x, y, pxPerBeat.value, rowHeight.value);

  // Right click or Erase tool deletes hit note
  if (event.button === 2 || tool.value === "erase") {
    if (hit) {
      const next = currentNotes.filter((_, idx) => idx !== hit.index);
      selectedIndices.value = new Set();
      commitNotes(next);
    }
    dragState.value = {
      mode: "erase",
      startX: x,
      startY: y,
      currentX: x,
      currentY: y,
      originNotes: currentNotes.map((n) => ({ ...n })),
      anchorIndex: -1,
      movedIndices: [],
    };
    return;
  }

  if (hit) {
    if (event.shiftKey) {
      const nextSel = new Set(selectedIndices.value);
      if (nextSel.has(hit.index)) nextSel.delete(hit.index);
      else nextSel.add(hit.index);
      selectedIndices.value = nextSel;
    } else if (!selectedIndices.value.has(hit.index)) {
      selectedIndices.value = new Set([hit.index]);
    }
    const movedIndices = Array.from(selectedIndices.value);
    dragState.value = {
      mode: hit.region === "resize-right" ? "resize" : "move",
      startX: x,
      startY: y,
      currentX: x,
      currentY: y,
      originNotes: currentNotes.map((n) => ({ ...n })),
      anchorIndex: hit.index,
      movedIndices,
    };
    auditionPitch(currentNotes[hit.index]!.pitch);
    redrawAll();
    return;
  }

  if (tool.value === "select") {
    selectedIndices.value = new Set();
    dragState.value = {
      mode: "marquee",
      startX: x,
      startY: y,
      currentX: x,
      currentY: y,
      originNotes: currentNotes.map((n) => ({ ...n })),
      anchorIndex: -1,
      movedIndices: [],
    };
    redrawAll();
    return;
  }

  // Draw tool on empty cell -> create note
  const pitch = yToPitch(y, rowHeight.value);
  const rawBeat = xToBeat(x, pxPerBeat.value);
  const start =
    gridSnap.value > 0 ? floorBeat(rawBeat, gridSnap.value) : Number(rawBeat.toFixed(4));
  const duration = Math.max(0.125, defaultNoteLength.value);
  const newNote: MidiNote = {
    pitch,
    start,
    duration,
    velocity: 0.85,
  };

  if (props.clip) {
    emit("toggle-note", newNote);
    return;
  }

  const nextNotes = [...currentNotes, newNote];
  const createdIdx = nextNotes.length - 1;
  selectedIndices.value = new Set([createdIdx]);
  commitNotes(nextNotes, true);
  auditionPitch(pitch);

  dragState.value = {
    mode: "draw",
    startX: x,
    startY: y,
    currentX: x,
    currentY: y,
    originNotes: nextNotes.map((n) => ({ ...n })),
    anchorIndex: createdIdx,
    movedIndices: [createdIdx],
  };
}

function onGridPointerMove(event: PointerEvent): void {
  const drag = dragState.value;
  const canvas = gridCanvasRef.value;
  if (!drag || !canvas) return;
  const { x, y } = getCanvasCoords(canvas, event);
  drag.currentX = x;
  drag.currentY = y;

  if (drag.mode === "erase") {
    const hit = hitTestNote(notes.value, x, y, pxPerBeat.value, rowHeight.value);
    if (hit) {
      commitNotes(
        notes.value.filter((_, idx) => idx !== hit.index),
        false,
      );
    }
    return;
  }

  if (drag.mode === "marquee") {
    const hits = selectNotesInRect(
      notes.value,
      { x1: drag.startX, y1: drag.startY, x2: x, y2: y },
      pxPerBeat.value,
      rowHeight.value,
    );
    selectedIndices.value = new Set(hits);
    redrawAll();
    return;
  }

  if (drag.mode === "move") {
    const deltaBeatsRaw = (x - drag.startX) / pxPerBeat.value;
    const deltaPitch = Math.round((drag.startY - y) / rowHeight.value);
    const updated = drag.originNotes.map((n) => ({ ...n }));
    for (const idx of drag.movedIndices) {
      const orig = drag.originNotes[idx];
      if (!orig) continue;
      const nextStart =
        gridSnap.value > 0
          ? snapBeat(orig.start + deltaBeatsRaw, gridSnap.value)
          : Math.max(0, orig.start + deltaBeatsRaw);
      const nextPitch = Math.max(MIN_MIDI_PITCH, Math.min(MAX_MIDI_PITCH, orig.pitch + deltaPitch));
      updated[idx] = { ...orig, start: nextStart, pitch: nextPitch };
    }
    commitNotes(updated, false);
    return;
  }

  if (drag.mode === "resize" || drag.mode === "draw") {
    const orig = drag.originNotes[drag.anchorIndex];
    if (!orig) return;
    const pointerBeat = xToBeat(x, pxPerBeat.value);
    const rawLen = pointerBeat - orig.start;
    const snappedLen =
      gridSnap.value > 0
        ? Math.max(gridSnap.value, snapBeat(rawLen, gridSnap.value))
        : Math.max(0.125, rawLen);
    if (drag.mode === "draw" && Math.abs(x - drag.startX) < 8) {
      return;
    }
    const updated = drag.originNotes.map((n) => ({ ...n }));
    updated[drag.anchorIndex] = { ...orig, duration: snappedLen };
    commitNotes(updated, false);
  }
}

function onGridPointerUp(event: PointerEvent): void {
  const canvas = gridCanvasRef.value;
  if (canvas?.hasPointerCapture(event.pointerId)) {
    canvas.releasePointerCapture(event.pointerId);
  }
  dragState.value = null;
  redrawAll();
}

function updateVelocityFromPointer(event: PointerEvent): void {
  const canvas = velocityCanvasRef.value;
  if (!canvas || notes.value.length === 0) return;
  const { x, y } = getCanvasCoords(canvas, event);
  const vel = Math.max(0.08, Math.min(1, Number((1 - y / velocityHeight).toFixed(2))));

  // Find closest note horizontally within 18px
  let bestIdx = -1;
  let bestDist = 18;
  notes.value.forEach((n, idx) => {
    const nx = beatToX(n.start, pxPerBeat.value) + 4;
    const dist = Math.abs(x - nx);
    if (dist < bestDist) {
      bestDist = dist;
      bestIdx = idx;
    }
  });
  if (bestIdx === -1) return;
  const updated = notes.value.map((n, idx) =>
    idx === bestIdx ? { ...n, velocity: vel } : { ...n },
  );
  commitNotes(updated, false);
}

function onVelocityPointerDown(event: PointerEvent): void {
  velocityDragging.value = true;
  updateVelocityFromPointer(event);
}

function onVelocityPointerMove(event: PointerEvent): void {
  if (!velocityDragging.value) return;
  updateVelocityFromPointer(event);
}

function onVelocityPointerUp(): void {
  velocityDragging.value = false;
}

function handleQuantize(): void {
  if (!activeChannel.value) return;
  daw.quantizeChannelNotes(
    activeChannel.value.id,
    gridSnap.value > 0 ? gridSnap.value : 0.25,
    selectedIndices.value.size > 0 ? selectedIndices.value : undefined,
  );
}

function handleTranspose(semitones: number): void {
  if (!activeChannel.value) return;
  daw.transposeChannelNotes(
    activeChannel.value.id,
    semitones,
    selectedIndices.value.size > 0 ? selectedIndices.value : undefined,
  );
}

function handleDuplicate(): void {
  if (!activeChannel.value) return;
  const added = daw.duplicateChannelNotes(
    activeChannel.value.id,
    selectedIndices.value.size > 0 ? selectedIndices.value : undefined,
  );
  if (added.length > 0) {
    selectedIndices.value = new Set(added);
  }
}

function handleCopy(): void {
  const src =
    selectedIndices.value.size > 0
      ? notes.value.filter((_, idx) => selectedIndices.value.has(idx))
      : notes.value;
  clipboard.value = src.map((n) => ({ ...n }));
}

function handlePaste(): void {
  if (clipboard.value.length === 0) return;
  const minStart = Math.min(...clipboard.value.map((n) => n.start));
  const maxEnd = Math.max(...clipboard.value.map((n) => n.start + n.duration));
  const shift = Math.max(1, maxEnd - minStart);
  const pasted = clipboard.value.map((n) => ({
    ...n,
    start: Number((n.start + shift).toFixed(4)),
  }));
  const baseLen = notes.value.length;
  commitNotes([...notes.value, ...pasted], true);
  selectedIndices.value = new Set(pasted.map((_, i) => baseLen + i));
}

function handleDeleteSelected(): void {
  if (selectedIndices.value.size === 0) return;
  const next = notes.value.filter((_, idx) => !selectedIndices.value.has(idx));
  selectedIndices.value = new Set();
  commitNotes(next, true);
}

function handleClearAll(): void {
  if (notes.value.length === 0) return;
  selectedIndices.value = new Set();
  commitNotes([], true);
}

function onKeyDown(event: KeyboardEvent): void {
  const target = event.target as HTMLElement | null;
  if (
    target &&
    (target.tagName === "INPUT" || target.tagName === "TEXTAREA" || target.tagName === "SELECT")
  ) {
    return;
  }
  if (event.key === "Delete" || event.key === "Backspace") {
    if (selectedIndices.value.size > 0) {
      event.preventDefault();
      handleDeleteSelected();
    }
  } else if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "c") {
    if (selectedIndices.value.size > 0) {
      handleCopy();
    }
  } else if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "v") {
    if (clipboard.value.length > 0) {
      event.preventDefault();
      handlePaste();
    }
  } else if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "d") {
    if (selectedIndices.value.size > 0) {
      event.preventDefault();
      handleDuplicate();
    }
  }
}

// Content-only redraw. Do NOT deep-watch notes or subscribe to the playhead here —
// that combination previously froze every browser by fully repainting 108 piano rows
// on every transport animation frame.
watch(
  [
    notes,
    ghostNotes,
    pxPerBeat,
    rowHeight,
    gridSnap,
    scaleHighlight,
    showGhosts,
    projectKey,
    totalBeats,
    selectedIndices,
    dragState,
  ],
  () => {
    void nextTick(redrawAll);
  },
);

watch(
  () => daw.isPlayingDaw,
  (playing) => {
    if (playing) {
      startPlayheadOverlayLoop();
    } else {
      stopPlayheadOverlayLoop();
    }
  },
);

watch(
  () => timeline.playheadBeat,
  () => {
    if (!daw.isPlayingDaw) {
      syncPlayheadOverlay();
    }
  },
);

let scrollRedrawRaf: number | null = null;
function onViewportScroll(): void {
  if (scrollRedrawRaf !== null) return;
  scrollRedrawRaf = window.requestAnimationFrame(() => {
    scrollRedrawRaf = null;
    redrawAll();
  });
}

onMounted(() => {
  window.addEventListener("keydown", onKeyDown);
  void nextTick(() => {
    redrawAll();
    // Scroll vertically to center around C4 (MIDI 60)
    if (scrollContainerRef.value) {
      const c4Y = pitchToY(66, rowHeight.value);
      scrollContainerRef.value.scrollTop = Math.max(0, c4Y - 60);
      scrollContainerRef.value.addEventListener("scroll", onViewportScroll, { passive: true });
    }
    if (daw.isPlayingDaw) {
      startPlayheadOverlayLoop();
    }
  });
});

onUnmounted(() => {
  window.removeEventListener("keydown", onKeyDown);
  scrollContainerRef.value?.removeEventListener("scroll", onViewportScroll);
  if (scrollRedrawRaf !== null) {
    window.cancelAnimationFrame(scrollRedrawRaf);
    scrollRedrawRaf = null;
  }
  stopPlayheadOverlayLoop();
});
</script>

<template>
  <div class="piano-roll-shell" data-testid="piano-roll">
    <!-- Toolbar -->
    <div class="pr-toolbar">
      <div class="pr-group">
        <span class="pr-badge">
          {{ isLegacyClipMode ? clip?.name : (activePattern?.name ?? "Pattern") }}
        </span>

        <label v-if="!isLegacyClipMode && daw.channels.length > 0" class="pr-field">
          <span>Ch</span>
          <select
            :value="daw.selectedChannelId ?? ''"
            aria-label="Piano Roll channel"
            @change="daw.selectedChannelId = ($event.target as HTMLSelectElement).value"
          >
            <option v-for="ch in daw.channels" :key="ch.id" :value="ch.id">
              {{ ch.name }}
            </option>
          </select>
        </label>

        <div class="tool-seg" role="group" aria-label="Piano Roll tools">
          <button
            type="button"
            class="seg-btn"
            :class="{ active: tool === 'draw' }"
            title="Draw / Move / Resize notes"
            @click="tool = 'draw'"
          >
            Draw
          </button>
          <button
            type="button"
            class="seg-btn"
            :class="{ active: tool === 'select' }"
            title="Marquee select notes"
            @click="tool = 'select'"
          >
            Select
          </button>
          <button
            type="button"
            class="seg-btn"
            :class="{ active: tool === 'erase' }"
            title="Erase notes"
            @click="tool = 'erase'"
          >
            Erase
          </button>
        </div>
      </div>

      <div class="pr-group">
        <label class="pr-field">
          <span>Grid</span>
          <select v-model.number="gridSnap" aria-label="Piano Roll grid">
            <option :value="1">1/4</option>
            <option :value="0.5">1/8</option>
            <option :value="0.25">1/16</option>
            <option :value="0.125">1/32</option>
            <option :value="0.3333">Triplet</option>
            <option :value="0">None</option>
          </select>
        </label>

        <label class="pr-field">
          <span>Len</span>
          <select v-model.number="defaultNoteLength" aria-label="Default note length">
            <option :value="0.25">1/16</option>
            <option :value="0.5">1/8</option>
            <option :value="1">1/4</option>
            <option :value="2">1/2</option>
            <option :value="4">1 bar</option>
          </select>
        </label>

        <button
          type="button"
          class="mini-btn"
          title="Quantize notes to grid"
          @click="handleQuantize"
        >
          Quantize
        </button>
        <button
          type="button"
          class="mini-btn"
          title="Transpose down 1 octave"
          @click="handleTranspose(-12)"
        >
          -12
        </button>
        <button
          type="button"
          class="mini-btn"
          title="Transpose down 1 semitone"
          @click="handleTranspose(-1)"
        >
          -1
        </button>
        <button
          type="button"
          class="mini-btn"
          title="Transpose up 1 semitone"
          @click="handleTranspose(1)"
        >
          +1
        </button>
        <button
          type="button"
          class="mini-btn"
          title="Transpose up 1 octave"
          @click="handleTranspose(12)"
        >
          +12
        </button>
        <button
          type="button"
          class="mini-btn"
          title="Duplicate selection (Ctrl+D)"
          @click="handleDuplicate"
        >
          Dup
        </button>
        <button
          v-if="selectedIndices.size > 0"
          type="button"
          class="mini-btn danger"
          @click="handleDeleteSelected"
        >
          Del ({{ selectedIndices.size }})
        </button>
        <button v-else-if="notes.length > 0" type="button" class="mini-btn" @click="handleClearAll">
          Clear
        </button>
      </div>

      <div class="pr-group">
        <button
          type="button"
          class="toggle-chip"
          :class="{ active: scaleHighlight }"
          :title="`Scale highlighting (${projectKey})`"
          @click="scaleHighlight = !scaleHighlight"
        >
          Scale: {{ projectKey }}
        </button>
        <button
          v-if="!isLegacyClipMode"
          type="button"
          class="toggle-chip"
          :class="{ active: showGhosts }"
          title="Show ghost notes from other channels in this pattern"
          @click="showGhosts = !showGhosts"
        >
          Ghosts
        </button>

        <div class="zoom-group">
          <button
            type="button"
            class="mini-btn"
            title="Zoom out horizontally"
            @click="pxPerBeat = Math.max(40, pxPerBeat - 16)"
          >
            −
          </button>
          <button
            type="button"
            class="mini-btn"
            title="Zoom in horizontally"
            @click="pxPerBeat = Math.min(200, pxPerBeat + 16)"
          >
            +
          </button>
        </div>

        <span class="note-count" data-testid="piano-roll-note-count">
          {{ notes.length }} notes
        </span>
      </div>
    </div>

    <!-- Main scrollable C0-B8 keyboard + Canvas grid -->
    <div ref="scrollContainerRef" class="pr-viewport">
      <!-- Beat ruler row -->
      <div class="pr-ruler-row">
        <div class="ruler-corner">C0–B8</div>
        <div class="ruler-track" :style="{ width: `${canvasWidth}px` }">
          <span
            v-for="bar in Math.ceil(totalBeats / 4)"
            :key="bar"
            class="ruler-bar"
            :style="{ left: `${(bar - 1) * 4 * pxPerBeat}px`, width: `${4 * pxPerBeat}px` }"
          >
            Bar {{ bar }}
          </span>
        </div>
      </div>

      <!-- Keys + Note Canvas -->
      <div class="pr-grid-row">
        <div class="piano-keys" :style="{ height: `${canvasHeight}px` }">
          <button
            v-for="pitch in pitchesDesc"
            :key="pitch"
            type="button"
            class="piano-key"
            :class="{
              black: isBlackKey(pitch),
              cKey: pitch % 12 === 0,
              inScale: scaleHighlight && isPitchInScale(pitch, scalePitchClasses),
            }"
            :style="{ height: `${rowHeight}px` }"
            :title="`Audition ${midiToLabel(pitch)} (MIDI ${pitch})`"
            @click="auditionPitch(pitch)"
          >
            <span v-if="pitch % 12 === 0 || rowHeight >= 15">{{ midiToLabel(pitch) }}</span>
          </button>
        </div>

        <div
          class="note-canvas-wrap"
          :style="{ width: `${canvasWidth}px`, height: `${canvasHeight}px` }"
        >
          <canvas
            ref="gridCanvasRef"
            class="note-canvas"
            data-testid="piano-roll-canvas"
            :style="{ width: `${canvasWidth}px`, height: `${canvasHeight}px` }"
            @pointerdown="onGridPointerDown"
            @pointermove="onGridPointerMove"
            @pointerup="onGridPointerUp"
            @contextmenu.prevent
          />
          <div
            ref="playheadOverlayRef"
            class="pr-playhead"
            data-testid="piano-roll-playhead"
            aria-hidden="true"
          />
        </div>
      </div>

      <!-- Bottom Velocity Lane -->
      <div class="pr-velocity-row">
        <div class="vel-label">VEL</div>
        <canvas
          ref="velocityCanvasRef"
          class="vel-canvas"
          data-testid="piano-roll-velocity-canvas"
          :style="{ width: `${canvasWidth}px`, height: `${velocityHeight}px` }"
          @pointerdown="onVelocityPointerDown"
          @pointermove="onVelocityPointerMove"
          @pointerup="onVelocityPointerUp"
          @pointerleave="onVelocityPointerUp"
        />
      </div>
    </div>
  </div>
</template>

<style scoped>
.piano-roll-shell {
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 260px;
  gap: 0.45rem;
}

.pr-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 0.4rem 0.6rem;
  padding: 0.35rem 0.5rem;
  border: 1px solid var(--daw-border);
  border-radius: 6px;
  background: var(--daw-bg-surface);
  max-width: 100%;
  overflow-x: auto;
}

.pr-group {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 0.3rem;
}

.pr-badge {
  font-size: 0.72rem;
  font-weight: 700;
  color: var(--daw-teal);
  padding: 0.14rem 0.4rem;
  border-radius: 4px;
  background: rgba(45, 212, 191, 0.12);
  border: 1px solid rgba(45, 212, 191, 0.35);
}

@media (max-width: 420px) {
  .pr-toolbar,
  .pr-group,
  .tool-seg {
    width: 100%;
    flex-wrap: wrap;
  }

  .pr-field,
  .pr-field select {
    max-width: 100%;
  }
}

.pr-field {
  display: inline-flex;
  align-items: center;
  gap: 0.25rem;
  font-size: 0.7rem;
  color: var(--daw-text-muted);
}

.pr-field select {
  height: 24px;
  padding: 0 0.35rem;
  border: 1px solid var(--daw-border);
  border-radius: 4px;
  background: var(--daw-bg-deep);
  color: var(--daw-text);
  font-size: 0.72rem;
}

.tool-seg,
.zoom-group {
  display: inline-flex;
  gap: 2px;
}

.seg-btn,
.mini-btn,
.toggle-chip {
  height: 24px;
  padding: 0 0.45rem;
  border-radius: 4px;
  border: 1px solid var(--daw-border);
  background: var(--daw-bg-deep);
  color: var(--daw-text-muted);
  font-size: 0.7rem;
  font-weight: 600;
  cursor: pointer;
}

.seg-btn.active,
.toggle-chip.active {
  border-color: var(--daw-teal);
  background: rgba(45, 212, 191, 0.16);
  color: var(--daw-teal);
}

.mini-btn:hover,
.seg-btn:hover,
.toggle-chip:hover {
  color: var(--daw-text);
  border-color: var(--daw-border-strong);
}

.mini-btn.danger {
  border-color: var(--daw-coral);
  color: var(--daw-coral);
}

.note-count {
  font-family: var(--daw-mono);
  font-size: 0.7rem;
  color: var(--daw-text-muted);
}

.pr-viewport {
  flex: 1 1 auto;
  overflow: auto;
  border: 1px solid var(--daw-border);
  border-radius: 6px;
  background: #0a0d14;
  min-height: 210px;
  max-height: 520px;
}

.pr-ruler-row {
  position: sticky;
  top: 0;
  z-index: 4;
  display: flex;
  background: #10141f;
  border-bottom: 1px solid var(--daw-border-strong);
  height: 22px;
}

.ruler-corner {
  position: sticky;
  left: 0;
  z-index: 5;
  width: 58px;
  flex-shrink: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  font-family: var(--daw-mono);
  font-size: 0.62rem;
  color: var(--daw-text-dim);
  background: #10141f;
  border-right: 1px solid var(--daw-border-strong);
}

.ruler-track {
  position: relative;
  height: 22px;
  flex-shrink: 0;
}

.ruler-bar {
  position: absolute;
  top: 0;
  bottom: 0;
  padding-left: 5px;
  display: flex;
  align-items: center;
  font-family: var(--daw-mono);
  font-size: 0.64rem;
  color: var(--daw-text-muted);
  border-left: 1px solid #2b354b;
  box-sizing: border-box;
}

.pr-grid-row {
  display: flex;
  position: relative;
}

.piano-keys {
  position: sticky;
  left: 0;
  z-index: 3;
  width: 58px;
  flex-shrink: 0;
  display: flex;
  flex-direction: column;
  border-right: 1px solid var(--daw-border-strong);
}

.piano-key {
  width: 100%;
  padding: 0 4px;
  border: none;
  border-bottom: 1px solid #161c29;
  display: flex;
  align-items: center;
  justify-content: flex-end;
  font-family: var(--daw-mono);
  font-size: 0.62rem;
  cursor: pointer;
  background: #232a3a;
  color: #cbd5e1;
  box-sizing: border-box;
}

.piano-key.black {
  background: #0d111a;
  color: #64748b;
}

.piano-key.cKey {
  border-bottom-color: #384661;
  color: var(--daw-teal);
  font-weight: 700;
}

.piano-key:hover {
  background: rgba(45, 212, 191, 0.25);
  color: #ffffff;
}

.note-canvas-wrap {
  position: relative;
  flex-shrink: 0;
}

.note-canvas {
  display: block;
  cursor: crosshair;
}

.pr-playhead {
  position: absolute;
  top: 0;
  bottom: 0;
  left: 0;
  width: 2px;
  margin-left: -1px;
  background: #f97316;
  pointer-events: none;
  z-index: 2;
  will-change: transform;
  opacity: 0;
}

.pr-velocity-row {
  position: sticky;
  bottom: 0;
  z-index: 4;
  display: flex;
  border-top: 1px solid var(--daw-border-strong);
  background: #0b0f17;
}

.vel-label {
  position: sticky;
  left: 0;
  z-index: 5;
  width: 58px;
  flex-shrink: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  font-family: var(--daw-mono);
  font-size: 0.64rem;
  font-weight: 700;
  color: var(--daw-text-muted);
  background: #10141f;
  border-right: 1px solid var(--daw-border-strong);
}

.vel-canvas {
  display: block;
  flex-shrink: 0;
  cursor: ns-resize;
}
</style>

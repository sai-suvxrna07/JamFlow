<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";

import type { AutomationClip, AutomationCurveType, AutomationPoint } from "../lib/api";
import { evaluateAutomationClip, sortAndClampPoints } from "../lib/audio/automationScheduler";
import { useDawStore } from "../stores/daw";

const props = defineProps<{
  clip: AutomationClip;
  lengthBeats: number;
  widthPx: number;
  heightPx: number;
}>();

const daw = useDawStore();
const canvasRef = ref<HTMLCanvasElement | null>(null);
const dragIndex = ref<number | null>(null);
const hoverInfo = ref<{ x: number; y: number; text: string } | null>(null);

const canvasWidth = computed(() => Math.max(48, Math.round(props.widthPx)));
const canvasHeight = computed(() => Math.max(28, Math.round(props.heightPx - 20)));

const sortedPoints = computed(() =>
  sortAndClampPoints(props.clip.points_json, props.clip.min_val, props.clip.max_val),
);

function beatToX(beat: number): number {
  const span = Math.max(0.5, props.lengthBeats);
  return Math.max(0, Math.min(canvasWidth.value, (beat / span) * canvasWidth.value));
}

function xToBeat(x: number): number {
  const span = Math.max(0.5, props.lengthBeats);
  const raw = (Math.max(0, Math.min(canvasWidth.value, x)) / canvasWidth.value) * span;
  return Math.round(raw * 4) / 4; // snap to 1/4 beat cleanly
}

function valueToY(value: number): number {
  const pad = 6;
  const usable = Math.max(8, canvasHeight.value - pad * 2);
  const norm =
    (value - props.clip.min_val) / Math.max(1e-6, props.clip.max_val - props.clip.min_val);
  return pad + (1 - Math.max(0, Math.min(1, norm))) * usable;
}

function yToValue(y: number): number {
  const pad = 6;
  const usable = Math.max(8, canvasHeight.value - pad * 2);
  const norm = 1 - Math.max(0, Math.min(1, (y - pad) / usable));
  const raw = props.clip.min_val + norm * (props.clip.max_val - props.clip.min_val);
  return Math.round(raw * 1000) / 1000;
}

function formatVal(value: number): string {
  if (props.clip.param_path === "frequency") return `${Math.round(value)} Hz`;
  if (props.clip.param_path === "pan") {
    if (Math.abs(value) < 0.03) return "C";
    return value < 0 ? `L${Math.round(-value * 100)}` : `R${Math.round(value * 100)}`;
  }
  return `${Math.round(value * 100)}%`;
}

function drawCurve(): void {
  const canvas = canvasRef.value;
  if (!canvas) return;
  const ctx = canvas.getContext("2d");
  if (!ctx) return;

  const w = canvasWidth.value;
  const h = canvasHeight.value;
  if (canvas.width !== w || canvas.height !== h) {
    canvas.width = w;
    canvas.height = h;
  }

  ctx.clearRect(0, 0, w, h);

  // Subtle horizontal reference grid (25%, 50%, 75%)
  ctx.strokeStyle = "rgba(148, 163, 184, 0.14)";
  ctx.lineWidth = 1;
  for (const frac of [0.25, 0.5, 0.75]) {
    const gy = Math.round(h * frac) + 0.5;
    ctx.beginPath();
    ctx.moveTo(0, gy);
    ctx.lineTo(w, gy);
    ctx.stroke();
  }

  // Sample curve across canvas pixels
  const color = props.clip.color || "#fb7185";
  const samples = Math.max(16, Math.min(180, Math.round(w / 3)));
  ctx.beginPath();
  for (let i = 0; i <= samples; i++) {
    const px = (i / samples) * w;
    const beat = (i / samples) * props.lengthBeats;
    const val = evaluateAutomationClip(props.clip, beat);
    const py = valueToY(val);
    if (i === 0) ctx.moveTo(px, py);
    else ctx.lineTo(px, py);
  }

  // Fill area under curve
  ctx.strokeStyle = color;
  ctx.lineWidth = 2;
  ctx.stroke();

  ctx.lineTo(w, h);
  ctx.lineTo(0, h);
  ctx.closePath();
  ctx.fillStyle = "rgba(251, 113, 133, 0.18)";
  ctx.fill();

  // Draw breakpoint nodes
  const pts = sortedPoints.value;
  for (let i = 0; i < pts.length; i++) {
    const pt = pts[i];
    const cx = beatToX(pt.beat);
    const cy = valueToY(pt.value);
    ctx.beginPath();
    ctx.arc(cx, cy, dragIndex.value === i ? 5.5 : 4, 0, Math.PI * 2);
    ctx.fillStyle = dragIndex.value === i ? "#ffffff" : "#0e1117";
    ctx.fill();
    ctx.lineWidth = 2;
    ctx.strokeStyle = color;
    ctx.stroke();
  }
}

function findPointIndexAt(x: number, y: number): number {
  const pts = sortedPoints.value;
  let best = -1;
  let bestDist = 11;
  for (let i = 0; i < pts.length; i++) {
    const dx = beatToX(pts[i].beat) - x;
    const dy = valueToY(pts[i].value) - y;
    const dist = Math.hypot(dx, dy);
    if (dist < bestDist) {
      bestDist = dist;
      best = i;
    }
  }
  return best;
}

function getLocalCoords(event: PointerEvent | MouseEvent): { x: number; y: number } {
  const rect = canvasRef.value?.getBoundingClientRect();
  if (!rect) return { x: 0, y: 0 };
  return {
    x: event.clientX - rect.left,
    y: event.clientY - rect.top,
  };
}

function cycleCurve(curve: AutomationCurveType): AutomationCurveType {
  if (curve === "linear") return "smooth";
  if (curve === "smooth") return "hold";
  return "linear";
}

function handlePointerDown(event: PointerEvent): void {
  event.stopPropagation();
  if (event.button !== 0) return;
  const { x, y } = getLocalCoords(event);
  const hitIdx = findPointIndexAt(x, y);

  if (hitIdx >= 0) {
    if (event.shiftKey) {
      const next: AutomationPoint[] = sortedPoints.value.map((pt, idx) =>
        idx === hitIdx ? { ...pt, curve: cycleCurve(pt.curve) } : { ...pt },
      );
      daw.setAutomationClipPoints(props.clip.id, next, true);
      return;
    }
    dragIndex.value = hitIdx;
    // Record a single undo checkpoint when drag starts
    const initial = sortedPoints.value.map((p) => ({ ...p }));
    daw.setAutomationClipPoints(props.clip.id, initial, true);
    canvasRef.value?.setPointerCapture(event.pointerId);
    return;
  }

  // Click on empty space -> add a new breakpoint
  const newBeat = xToBeat(x);
  const newVal = yToValue(y);
  const next: AutomationPoint[] = [
    ...sortedPoints.value.map((p) => ({ ...p })),
    { beat: newBeat, value: newVal, curve: "linear", tension: 0 },
  ];
  daw.setAutomationClipPoints(props.clip.id, next, true);
}

function handlePointerMove(event: PointerEvent): void {
  const { x, y } = getLocalCoords(event);
  const beat = xToBeat(x);
  const val = yToValue(y);
  hoverInfo.value = { x, y, text: `B${beat.toFixed(2)} · ${formatVal(val)}` };

  if (dragIndex.value === null) return;
  event.stopPropagation();
  const idx = dragIndex.value;
  const pts = sortedPoints.value.map((p) => ({ ...p }));
  if (!pts[idx]) return;
  pts[idx] = { ...pts[idx], beat, value: val };
  daw.setAutomationClipPoints(props.clip.id, pts, false);
}

function handlePointerUp(event: PointerEvent): void {
  if (dragIndex.value !== null) {
    event.stopPropagation();
    dragIndex.value = null;
  }
}

function handleContextMenu(event: MouseEvent): void {
  event.preventDefault();
  event.stopPropagation();
  const { x, y } = getLocalCoords(event);
  const hitIdx = findPointIndexAt(x, y);
  if (hitIdx >= 0 && sortedPoints.value.length > 1) {
    const next = sortedPoints.value.filter((_, idx) => idx !== hitIdx).map((p) => ({ ...p }));
    daw.setAutomationClipPoints(props.clip.id, next, true);
  }
}

function handleDoubleClick(event: MouseEvent): void {
  event.stopPropagation();
  const { x, y } = getLocalCoords(event);
  const hitIdx = findPointIndexAt(x, y);
  if (hitIdx >= 0 && sortedPoints.value.length > 1) {
    const next = sortedPoints.value.filter((_, idx) => idx !== hitIdx).map((p) => ({ ...p }));
    daw.setAutomationClipPoints(props.clip.id, next, true);
  }
}

watch(
  () => [props.clip.points_json, props.lengthBeats, canvasWidth.value, canvasHeight.value],
  () => drawCurve(),
  { deep: true },
);

onMounted(() => drawCurve());
</script>

<template>
  <div
    class="auto-overlay"
    data-testid="automation-clip-overlay"
    :data-clip-id="clip.id"
    :data-point-count="sortedPoints.length"
  >
    <canvas
      ref="canvasRef"
      class="auto-canvas"
      data-testid="automation-clip-canvas"
      :width="canvasWidth"
      :height="canvasHeight"
      title="Click to add point · Drag to move · Right-click or double-click to delete · Shift+click to change curve"
      @pointerdown="handlePointerDown"
      @pointermove="handlePointerMove"
      @pointerup="handlePointerUp"
      @pointerleave="hoverInfo = null"
      @contextmenu="handleContextMenu"
      @dblclick="handleDoubleClick"
    />
    <span class="auto-count-badge" data-testid="automation-point-count">
      {{ sortedPoints.length }} pts
    </span>
    <span v-if="hoverInfo" class="auto-tooltip">
      {{ hoverInfo.text }}
    </span>
  </div>
</template>

<style scoped>
.auto-overlay {
  position: relative;
  width: 100%;
  flex: 1;
  min-height: 0;
  overflow: hidden;
  user-select: none;
}

.auto-canvas {
  display: block;
  width: 100%;
  height: 100%;
  cursor: crosshair;
}

.auto-count-badge {
  position: absolute;
  right: 4px;
  bottom: 2px;
  font-size: 0.62rem;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  color: #fecdd3;
  background: rgba(14, 17, 23, 0.72);
  padding: 0.05rem 0.3rem;
  border-radius: 3px;
  pointer-events: none;
}

.auto-tooltip {
  position: absolute;
  left: 4px;
  bottom: 2px;
  font-size: 0.62rem;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  color: #f8fafc;
  background: rgba(14, 17, 23, 0.85);
  border: 1px solid rgba(251, 113, 133, 0.45);
  padding: 0.05rem 0.3rem;
  border-radius: 3px;
  pointer-events: none;
}
</style>

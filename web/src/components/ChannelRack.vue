<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from "vue";

import type { AssetRecord, AutomationTargetType, Channel, ChannelKind } from "../lib/api";
import { type StarterSample, useDawStore } from "../stores/daw";
import { useTimelineStore } from "../stores/timeline";

const daw = useDawStore();
const timeline = useTimelineStore();

interface ChannelAutoMenuTarget {
  name: string;
  targetType: AutomationTargetType;
  targetId: string;
  paramPath: string;
  minVal: number;
  maxVal: number;
  initialValue: number;
}

const autoMenu = ref<{ x: number; y: number; target: ChannelAutoMenuTarget } | null>(null);

function openAutoMenu(event: MouseEvent, target: ChannelAutoMenuTarget): void {
  autoMenu.value = { x: event.clientX, y: event.clientY, target };
}

function closeAutoMenu(): void {
  autoMenu.value = null;
}

function confirmCreateAutomationClip(): void {
  if (!autoMenu.value) return;
  daw.createAutomationClipForTarget(autoMenu.value.target);
  autoMenu.value = null;
}

onMounted(() => {
  if (typeof window !== "undefined") {
    window.addEventListener("click", closeAutoMenu);
  }
});

onBeforeUnmount(() => {
  if (typeof window !== "undefined") {
    window.removeEventListener("click", closeAutoMenu);
  }
});

const graphEditorOpen = ref(false);
const graphMetric = ref<"velocity" | "pitch">("velocity");
const newChannelKind = ref<ChannelKind>("sampler");
const renamingPattern = ref(false);
const renameDraft = ref("");
const dragOverChannelId = ref<string | null>(null);
const dragOverRack = ref(false);

// Pointer drag-painting on step grid
const paintState = ref<{ channelId: string; activeValue: boolean } | null>(null);

const activePattern = computed(() => daw.activePattern);
const stepCount = computed(() => activePattern.value?.step_count ?? 16);
const swingPercent = computed(() => Math.round((activePattern.value?.swing ?? 0) * 100));

const selectedChannel = computed(() => daw.selectedChannel);
const selectedSteps = computed(() => {
  if (!selectedChannel.value) return [];
  return daw.getStepsForChannel(selectedChannel.value.id);
});

function beginRename(): void {
  if (!activePattern.value) return;
  renameDraft.value = activePattern.value.name;
  renamingPattern.value = true;
}

function commitRename(): void {
  if (activePattern.value && renameDraft.value.trim()) {
    daw.renamePattern(activePattern.value.id, renameDraft.value);
  }
  renamingPattern.value = false;
}

function handleAddChannel(): void {
  daw.addChannel(newChannelKind.value);
}

function onStepPointerDown(channelId: string, stepIndex: number, event: PointerEvent): void {
  if (event.button === 2) {
    daw.setStepActive(channelId, stepIndex, false);
    paintState.value = { channelId, activeValue: false };
    return;
  }
  const steps = daw.getStepsForChannel(channelId);
  const nextActive = !(steps[stepIndex]?.active ?? false);
  daw.setStepActive(channelId, stepIndex, nextActive);
  daw.selectedChannelId = channelId;
  paintState.value = { channelId, activeValue: nextActive };
}

function onStepPointerEnter(channelId: string, stepIndex: number): void {
  if (!paintState.value || paintState.value.channelId !== channelId) return;
  daw.setStepActive(channelId, stepIndex, paintState.value.activeValue);
}

function endPaint(): void {
  paintState.value = null;
}

function cycleMixerInsert(channel: Channel, delta = 1): void {
  const next = (channel.mixer_insert_index + delta + 17) % 17;
  daw.updateChannel(channel.id, { mixer_insert_index: next });
}

function onChannelClick(channel: Channel): void {
  daw.selectedChannelId = channel.id;
  daw.auditionChannel(channel.id);
}

function onChannelDragOver(channelId: string, event: DragEvent): void {
  event.preventDefault();
  dragOverChannelId.value = channelId;
}

function onChannelDragLeave(channelId: string): void {
  if (dragOverChannelId.value === channelId) {
    dragOverChannelId.value = null;
  }
}

function parseDropPayload(
  event: DragEvent,
): { kind: "sample"; data: StarterSample } | { kind: "asset"; data: AssetRecord } | null {
  const sampleRaw = event.dataTransfer?.getData("application/x-musico-sample");
  if (sampleRaw) {
    try {
      return { kind: "sample", data: JSON.parse(sampleRaw) as StarterSample };
    } catch {
      return null;
    }
  }
  const assetRaw = event.dataTransfer?.getData("application/x-musico-asset");
  if (assetRaw) {
    try {
      return { kind: "asset", data: JSON.parse(assetRaw) as AssetRecord };
    } catch {
      return null;
    }
  }
  return null;
}

function onChannelDrop(channelId: string, event: DragEvent): void {
  event.preventDefault();
  event.stopPropagation();
  dragOverChannelId.value = null;
  dragOverRack.value = false;
  const payload = parseDropPayload(event);
  if (!payload) return;
  if (payload.kind === "sample") {
    daw.applyStarterSample(payload.data, channelId);
  } else {
    daw.applyAssetSample(payload.data, channelId);
  }
}

function onRackDragOver(event: DragEvent): void {
  event.preventDefault();
  dragOverRack.value = true;
}

function onRackDragLeave(): void {
  dragOverRack.value = false;
}

function onRackDrop(event: DragEvent): void {
  event.preventDefault();
  dragOverRack.value = false;
  dragOverChannelId.value = null;
  const payload = parseDropPayload(event);
  if (!payload) return;
  if (payload.kind === "sample") {
    daw.applyStarterSample(payload.data);
  } else {
    daw.applyAssetSample(payload.data);
  }
}

function handleTogglePatPlay(): void {
  timeline.playbackMode = "pat";
  void daw.togglePatternPlayback();
}
</script>

<template>
  <section
    class="channel-rack"
    :class="{ 'rack-drop-active': dragOverRack }"
    aria-label="Channel Rack"
    @pointerup="endPaint"
    @pointerleave="endPaint"
    @dragover="onRackDragOver"
    @dragleave="onRackDragLeave"
    @drop="onRackDrop"
  >
    <!-- Pattern Header Toolbar -->
    <header class="rack-toolbar">
      <div class="rack-group">
        <button
          type="button"
          class="rack-play-btn"
          :class="{ playing: daw.isPlayingPattern }"
          :title="daw.isPlayingPattern ? 'Stop Pattern' : 'Play Pattern (PAT mode)'"
          @click="handleTogglePatPlay"
        >
          {{ daw.isPlayingPattern ? "■ Stop PAT" : "▶ Play PAT" }}
        </button>

        <template v-if="!renamingPattern">
          <select
            class="rack-select"
            aria-label="Active pattern"
            :value="activePattern?.id"
            @change="daw.selectPattern(($event.target as HTMLSelectElement).value)"
          >
            <option v-for="pat in daw.patterns" :key="pat.id" :value="pat.id">
              {{ pat.name }}
            </option>
          </select>
          <button type="button" class="rack-chip" title="Rename pattern" @click="beginRename">
            Rename
          </button>
        </template>
        <form v-else class="rename-form" @submit.prevent="commitRename">
          <input
            v-model="renameDraft"
            type="text"
            class="rename-input"
            maxlength="120"
            aria-label="Pattern name"
            @blur="commitRename"
          />
        </form>

        <button
          type="button"
          class="rack-chip accent"
          title="Create new empty pattern"
          @click="daw.createPattern()"
        >
          + New
        </button>
        <button
          type="button"
          class="rack-chip"
          title="Duplicate active pattern"
          @click="daw.duplicatePattern()"
        >
          Duplicate
        </button>
      </div>

      <div class="rack-group">
        <label class="rack-control">
          <span>Steps</span>
          <select
            class="rack-select compact"
            aria-label="Pattern step count"
            :value="stepCount"
            @change="
              daw.setPatternStepCount(
                Number(($event.target as HTMLSelectElement).value) as 16 | 32 | 64,
              )
            "
          >
            <option :value="16">16</option>
            <option :value="32">32</option>
            <option :value="64">64</option>
          </select>
        </label>

        <label class="rack-control swing-control">
          <span>Swing {{ swingPercent }}%</span>
          <input
            type="range"
            min="0"
            max="1"
            step="0.02"
            aria-label="Pattern swing"
            :value="activePattern?.swing ?? 0"
            @input="daw.setPatternSwing(Number(($event.target as HTMLInputElement).value))"
          />
        </label>

        <button
          type="button"
          class="rack-chip"
          :class="{ active: graphEditorOpen }"
          title="Toggle per-step velocity & pitch graph editor"
          @click="graphEditorOpen = !graphEditorOpen"
        >
          Graph
        </button>
      </div>

      <div class="rack-group">
        <select
          v-model="newChannelKind"
          class="rack-select compact"
          aria-label="New channel instrument"
        >
          <option value="sampler">Sampler</option>
          <option value="synth">Subtractive Synth</option>
          <option value="fm_synth">FM Synth</option>
        </select>
        <button type="button" class="rack-chip accent" @click="handleAddChannel">+ Channel</button>
      </div>
    </header>

    <p v-if="daw.error" class="feedback error rack-error" role="alert">{{ daw.error }}</p>

    <!-- Channel Rows -->
    <div class="rack-rows">
      <div
        v-for="channel in daw.channels"
        :key="channel.id"
        class="channel-row"
        :class="{
          selected: selectedChannel?.id === channel.id,
          'drop-highlight': dragOverChannelId === channel.id,
        }"
        @dragover="onChannelDragOver(channel.id, $event)"
        @dragleave="onChannelDragLeave(channel.id)"
        @drop="onChannelDrop(channel.id, $event)"
      >
        <div class="channel-controls">
          <button
            type="button"
            class="led-btn"
            :class="{ on: !channel.muted }"
            :title="channel.muted ? 'Unmute channel' : 'Mute channel'"
            :aria-label="`Mute ${channel.name}`"
            @click="daw.updateChannel(channel.id, { muted: !channel.muted })"
          >
            M
          </button>
          <button
            type="button"
            class="led-btn solo"
            :class="{ on: channel.solo }"
            :title="channel.solo ? 'Unsolo channel' : 'Solo channel'"
            :aria-label="`Solo ${channel.name}`"
            @click="daw.updateChannel(channel.id, { solo: !channel.solo })"
          >
            S
          </button>

          <input
            type="range"
            class="mini-slider"
            min="0"
            max="1.5"
            step="0.05"
            :value="channel.volume"
            :title="`Volume: ${Math.round(channel.volume * 100)}% (right-click to automate)`"
            :aria-label="`${channel.name} volume`"
            @contextmenu.prevent.stop="
              openAutoMenu($event, {
                name: `${channel.name} Volume`,
                targetType: 'channel',
                targetId: channel.id,
                paramPath: 'volume',
                minVal: 0,
                maxVal: 1.5,
                initialValue: channel.volume,
              })
            "
            @input="
              daw.updateChannel(channel.id, {
                volume: Number(($event.target as HTMLInputElement).value),
              })
            "
          />

          <input
            type="range"
            class="mini-slider pan"
            min="-1"
            max="1"
            step="0.05"
            :value="channel.pan"
            :title="`Pan: ${channel.pan === 0 ? 'C' : channel.pan < 0 ? `L${Math.round(-channel.pan * 100)}` : `R${Math.round(channel.pan * 100)}`} (right-click to automate)`"
            :aria-label="`${channel.name} pan`"
            @contextmenu.prevent.stop="
              openAutoMenu($event, {
                name: `${channel.name} Pan`,
                targetType: 'channel',
                targetId: channel.id,
                paramPath: 'pan',
                minVal: -1,
                maxVal: 1,
                initialValue: channel.pan,
              })
            "
            @input="
              daw.updateChannel(channel.id, {
                pan: Number(($event.target as HTMLInputElement).value),
              })
            "
          />

          <button
            type="button"
            class="insert-badge"
            title="Target Mixer Insert (click to cycle)"
            @click="cycleMixerInsert(channel, 1)"
            @contextmenu.prevent="cycleMixerInsert(channel, -1)"
          >
            {{ channel.mixer_insert_index === 0 ? "M" : channel.mixer_insert_index }}
          </button>

          <button
            type="button"
            class="channel-plate"
            :style="{ '--ch-color': channel.color }"
            :title="`Audition ${channel.name} (${channel.kind})`"
            @click="onChannelClick(channel)"
          >
            <span class="plate-name">{{ channel.name }}</span>
            <span class="plate-kind">{{ channel.kind === "fm_synth" ? "FM" : channel.kind }}</span>
          </button>

          <div class="quick-fill-group">
            <button
              type="button"
              class="fill-btn"
              title="Fill every 4 steps"
              @click="daw.fillChannelSteps(channel.id, 4)"
            >
              4
            </button>
            <button
              type="button"
              class="fill-btn"
              title="Fill every 2 steps"
              @click="daw.fillChannelSteps(channel.id, 2)"
            >
              2
            </button>
            <button
              type="button"
              class="fill-btn"
              title="Clear steps"
              @click="daw.clearChannelSteps(channel.id)"
            >
              ×
            </button>
            <button
              type="button"
              class="fill-btn danger"
              :title="`Delete ${channel.name}`"
              @click="daw.deleteChannel(channel.id)"
            >
              Del
            </button>
          </div>
        </div>

        <!-- Step Sequencer LED Grid -->
        <div
          class="step-grid"
          :style="{ gridTemplateColumns: `repeat(${stepCount}, minmax(18px, 1fr))` }"
          @contextmenu.prevent
        >
          <button
            v-for="(step, idx) in daw.getStepsForChannel(channel.id)"
            :key="idx"
            type="button"
            class="step-cell"
            :class="{
              active: step.active,
              altBeat: Math.floor(idx / 4) % 2 === 1,
              playhead: daw.currentStep === idx,
            }"
            :style="
              step.active
                ? {
                    '--step-color': channel.color,
                    '--step-alpha': Math.max(0.35, step.velocity),
                  }
                : undefined
            "
            :aria-label="`${channel.name} step ${idx + 1}`"
            :aria-pressed="step.active"
            @pointerdown.prevent="onStepPointerDown(channel.id, idx, $event)"
            @pointerenter="onStepPointerEnter(channel.id, idx)"
          >
            <span class="step-led" />
          </button>
        </div>
      </div>

      <div v-if="daw.channels.length === 0" class="rack-empty">
        Drop a sample from the Browser or click <strong>+ Channel</strong> to begin.
      </div>
    </div>

    <!-- Per-Step Graph Editor Drawer (Velocity & Pitch Offset) -->
    <div v-if="graphEditorOpen && selectedChannel" class="graph-drawer">
      <div class="graph-header">
        <span class="graph-title">
          Graph Editor · <strong>{{ selectedChannel.name }}</strong>
        </span>
        <div class="graph-tabs">
          <button
            type="button"
            class="rack-chip"
            :class="{ active: graphMetric === 'velocity' }"
            @click="graphMetric = 'velocity'"
          >
            Velocity
          </button>
          <button
            type="button"
            class="rack-chip"
            :class="{ active: graphMetric === 'pitch' }"
            @click="graphMetric = 'pitch'"
          >
            Pitch (±12)
          </button>
        </div>
      </div>

      <div
        class="graph-bars"
        :style="{ gridTemplateColumns: `repeat(${stepCount}, minmax(18px, 1fr))` }"
      >
        <div v-for="(step, idx) in selectedSteps" :key="idx" class="graph-col">
          <template v-if="graphMetric === 'velocity'">
            <input
              type="range"
              class="graph-slider"
              min="0.1"
              max="1"
              step="0.05"
              :value="step.velocity"
              :aria-label="`Step ${idx + 1} velocity`"
              @input="
                daw.setStepVelocity(
                  selectedChannel.id,
                  idx,
                  Number(($event.target as HTMLInputElement).value),
                )
              "
            />
            <span class="graph-val">{{ Math.round(step.velocity * 100) }}</span>
          </template>
          <template v-else>
            <input
              type="range"
              class="graph-slider"
              min="-12"
              max="12"
              step="1"
              :value="step.pitch_offset"
              :aria-label="`Step ${idx + 1} pitch offset`"
              @input="
                daw.setStepPitchOffset(
                  selectedChannel.id,
                  idx,
                  Number(($event.target as HTMLInputElement).value),
                )
              "
            />
            <span class="graph-val">
              {{ step.pitch_offset > 0 ? `+${step.pitch_offset}` : step.pitch_offset }}
            </span>
          </template>
        </div>
      </div>
    </div>

    <footer class="rack-drop-hint">
      Tip: Drag any sample from the left <strong>Browser</strong> onto a channel to swap its sound,
      or drop anywhere on the rack to add a new sampler channel. Right-click Volume/Pan to automate.
    </footer>

    <div
      v-if="autoMenu"
      class="rack-auto-menu"
      data-testid="rack-auto-context-menu"
      :style="{ left: `${autoMenu.x}px`, top: `${autoMenu.y}px` }"
      @click.stop
    >
      <button
        type="button"
        class="rack-auto-btn"
        data-testid="rack-create-automation-clip-btn"
        @click="confirmCreateAutomationClip"
      >
        Create automation clip ({{ autoMenu.target.name }})
      </button>
    </div>
  </section>
</template>

<style scoped>
.channel-rack {
  display: flex;
  flex-direction: column;
  gap: 0.5rem;
  height: 100%;
  min-height: 0;
  color: var(--daw-text);
}

.channel-rack.rack-drop-active {
  outline: 1px dashed var(--daw-amber);
  outline-offset: -3px;
}

.rack-toolbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 0.45rem;
  padding: 0.35rem 0.5rem;
  background: var(--daw-bg-elevated);
  border: 1px solid var(--daw-border);
  border-radius: 6px;
}

.rack-group {
  display: flex;
  align-items: center;
  gap: 0.35rem;
  flex-wrap: wrap;
}

.rack-play-btn {
  padding: 0.28rem 0.65rem;
  border-radius: 5px;
  border: 1px solid var(--daw-border-strong);
  background: var(--daw-bg-surface);
  color: var(--daw-text);
  font-size: 0.75rem;
  font-weight: 700;
  cursor: pointer;
}

.rack-play-btn.playing {
  background: var(--daw-amber);
  border-color: var(--daw-amber);
  color: #11141b;
}

.rack-select {
  background: var(--daw-bg-deep);
  border: 1px solid var(--daw-border);
  color: var(--daw-text);
  border-radius: 5px;
  padding: 0.24rem 0.45rem;
  font-size: 0.76rem;
}

.rack-select.compact {
  padding: 0.22rem 0.35rem;
}

.rename-input {
  background: var(--daw-bg-deep);
  border: 1px solid var(--daw-teal);
  color: var(--daw-text);
  border-radius: 5px;
  padding: 0.22rem 0.45rem;
  font-size: 0.76rem;
  width: 140px;
}

.rack-chip {
  padding: 0.24rem 0.5rem;
  border-radius: 5px;
  border: 1px solid var(--daw-border);
  background: var(--daw-bg-surface);
  color: var(--daw-text-muted);
  font-size: 0.73rem;
  font-weight: 600;
  cursor: pointer;
}

.rack-chip:hover {
  color: var(--daw-text);
  border-color: var(--daw-border-strong);
}

.rack-chip.accent {
  border-color: rgba(45, 212, 191, 0.45);
  color: var(--daw-teal);
}

.rack-chip.active {
  background: var(--daw-bg-hover);
  border-color: var(--daw-amber);
  color: var(--daw-amber);
}

.rack-control {
  display: inline-flex;
  align-items: center;
  gap: 0.35rem;
  font-size: 0.73rem;
  color: var(--daw-text-muted);
}

.swing-control input[type="range"] {
  width: 78px;
  accent-color: var(--daw-amber);
}

.rack-rows {
  display: flex;
  flex-direction: column;
  gap: 0.32rem;
  overflow-x: auto;
  overflow-y: auto;
  flex: 1;
  min-height: 0;
  padding-right: 0.15rem;
}

.channel-row {
  display: grid;
  grid-template-columns: 340px 1fr;
  align-items: center;
  gap: 0.5rem;
  padding: 0.3rem 0.45rem;
  background: var(--daw-bg-surface);
  border: 1px solid var(--daw-border);
  border-radius: 6px;
}

.channel-row.selected {
  border-color: var(--daw-border-strong);
  background: var(--daw-bg-elevated);
}

.channel-row.drop-highlight {
  border-color: var(--daw-amber);
  box-shadow: 0 0 0 1px var(--daw-amber);
}

.channel-controls {
  display: flex;
  align-items: center;
  gap: 0.28rem;
  min-width: 0;
}

.led-btn {
  width: 20px;
  height: 20px;
  border-radius: 4px;
  border: 1px solid var(--daw-border);
  background: var(--daw-bg-deep);
  color: var(--daw-text-dim);
  font-size: 0.65rem;
  font-weight: 700;
  cursor: pointer;
  flex-shrink: 0;
}

.led-btn.on {
  background: rgba(132, 204, 22, 0.2);
  border-color: var(--daw-lime);
  color: var(--daw-lime);
}

.led-btn.solo.on {
  background: rgba(245, 158, 11, 0.24);
  border-color: var(--daw-amber);
  color: var(--daw-amber);
}

.mini-slider {
  width: 44px;
  accent-color: var(--daw-teal);
  cursor: pointer;
}

.mini-slider.pan {
  width: 38px;
  accent-color: var(--daw-sky);
}

.insert-badge {
  min-width: 24px;
  height: 20px;
  border-radius: 4px;
  border: 1px solid var(--daw-border);
  background: var(--daw-bg-deep);
  color: var(--daw-amber);
  font-family: var(--daw-mono);
  font-size: 0.68rem;
  font-weight: 700;
  cursor: pointer;
  flex-shrink: 0;
}

.channel-plate {
  flex: 1;
  min-width: 82px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.3rem;
  padding: 0.26rem 0.45rem;
  border-radius: 5px;
  border: 1px solid var(--daw-border);
  border-left: 3px solid var(--ch-color, var(--daw-sky));
  background: var(--daw-bg-deep);
  color: var(--daw-text);
  font-size: 0.74rem;
  font-weight: 600;
  cursor: pointer;
  overflow: hidden;
}

.channel-plate:hover {
  border-color: var(--daw-border-strong);
}

.plate-name {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.plate-kind {
  font-size: 0.6rem;
  text-transform: uppercase;
  color: var(--daw-text-dim);
  flex-shrink: 0;
}

.quick-fill-group {
  display: flex;
  align-items: center;
  gap: 0.16rem;
  flex-shrink: 0;
}

.fill-btn {
  padding: 0.14rem 0.28rem;
  border-radius: 3px;
  border: 1px solid var(--daw-border);
  background: transparent;
  color: var(--daw-text-dim);
  font-size: 0.64rem;
  cursor: pointer;
}

.fill-btn:hover {
  color: var(--daw-text);
  border-color: var(--daw-border-strong);
}

.fill-btn.danger:hover {
  color: var(--daw-coral);
  border-color: var(--daw-coral);
}

.step-grid {
  display: grid;
  gap: 3px;
  min-width: 310px;
}

.step-cell {
  height: 28px;
  border-radius: 4px;
  border: 1px solid var(--daw-border);
  background: #1b2230;
  cursor: pointer;
  padding: 3px;
  display: flex;
  align-items: flex-end;
  justify-content: center;
  transition:
    transform 0.04s ease,
    border-color 0.08s ease;
}

.step-cell.altBeat {
  background: #242938;
}

.step-cell:hover {
  border-color: var(--daw-border-strong);
}

.step-cell.playhead {
  box-shadow: inset 0 0 0 1px #ffffff;
}

.step-led {
  width: 100%;
  height: 100%;
  border-radius: 2px;
  background: transparent;
}

.step-cell.active {
  border-color: var(--step-color, var(--daw-amber));
}

.step-cell.active .step-led {
  background: var(--step-color, var(--daw-amber));
  opacity: var(--step-alpha, 0.9);
  box-shadow: 0 0 6px rgba(245, 158, 11, 0.35);
}

.graph-drawer {
  border: 1px solid var(--daw-border);
  border-radius: 6px;
  background: var(--daw-bg-deep);
  padding: 0.45rem 0.55rem;
  display: flex;
  flex-direction: column;
  gap: 0.4rem;
}

.graph-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: 0.74rem;
  color: var(--daw-text-muted);
}

.graph-tabs {
  display: flex;
  gap: 0.25rem;
}

.graph-bars {
  display: grid;
  gap: 4px;
  overflow-x: auto;
}

.graph-col {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 0.2rem;
}

.graph-slider {
  writing-mode: vertical-lr;
  direction: rtl;
  height: 58px;
  width: 16px;
  accent-color: var(--daw-amber);
}

.graph-val {
  font-family: var(--daw-mono);
  font-size: 0.62rem;
  color: var(--daw-text-dim);
}

.rack-empty {
  padding: 1.5rem;
  text-align: center;
  font-size: 0.82rem;
  color: var(--daw-text-muted);
  border: 1px dashed var(--daw-border);
  border-radius: 6px;
}

.rack-drop-hint {
  font-size: 0.7rem;
  color: var(--daw-text-dim);
  padding: 0.1rem 0.2rem;
}

.rack-error {
  margin: 0;
  font-size: 0.78rem;
}

.rack-auto-menu {
  position: fixed;
  z-index: 60;
  background: #0f172a;
  border: 1px solid #38bdf8;
  border-radius: 6px;
  padding: 4px;
  box-shadow: 0 10px 28px rgba(0, 0, 0, 0.55);
}

.rack-auto-btn {
  display: block;
  width: 100%;
  border: none;
  background: transparent;
  color: #e2e8f0;
  font-size: 0.72rem;
  font-weight: 600;
  padding: 5px 9px;
  border-radius: 4px;
  cursor: pointer;
  text-align: left;
  white-space: nowrap;
}

.rack-auto-btn:hover {
  background: rgba(56, 189, 248, 0.18);
  color: #f8fafc;
}
</style>

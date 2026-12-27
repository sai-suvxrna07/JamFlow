<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from "vue";

import type { AssetRecord, AutomationTargetType, Channel, ChannelKind } from "../lib/api";
import { readChannelDarkTone } from "../lib/audio/darkTone";
import {
  BUILTIN_INSTRUMENT_PRESETS,
  filterInstrumentPresets,
  getCategoryMeta,
  getChannelPreset,
  getInstrumentPresetById,
  INSTRUMENT_CATEGORIES,
  type InstrumentCategory,
  type InstrumentPreset,
} from "../lib/audio/presets";
import { type StarterSample, useDawStore } from "../stores/daw";
import { useTimelineStore } from "../stores/timeline";

const daw = useDawStore();
const timeline = useTimelineStore();

function channelDark(channel: Channel) {
  return readChannelDarkTone(channel);
}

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

// Inline Preset Picker modal/popover for swapping any channel's instrument
const presetPickerChannelId = ref<string | null>(null);
const pickerSearch = ref("");
const pickerCategory = ref<InstrumentCategory | "all">("all");

const presetPickerChannel = computed(
  () => daw.channels.find((c) => c.id === presetPickerChannelId.value) ?? null,
);

const pickerPresets = computed(() =>
  filterInstrumentPresets(pickerSearch.value, pickerCategory.value),
);

const toolbarPresetGroups = INSTRUMENT_CATEGORIES.map((cat) => ({
  id: cat.id,
  label: cat.label,
  presets: BUILTIN_INSTRUMENT_PRESETS.filter((p) => p.category === cat.id),
}));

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

function openPresetPicker(channel: Channel): void {
  daw.selectedChannelId = channel.id;
  presetPickerChannelId.value = channel.id;
  pickerSearch.value = "";
  const existing = getChannelPreset(channel);
  pickerCategory.value = existing ? existing.category : "all";
}

function closePresetPicker(): void {
  presetPickerChannelId.value = null;
}

function selectPresetForChannel(preset: InstrumentPreset): void {
  if (!presetPickerChannelId.value) return;
  daw.applyInstrumentPreset(preset, presetPickerChannelId.value);
  presetPickerChannelId.value = null;
}

function onGlobalKeydown(event: KeyboardEvent): void {
  if (event.key === "Escape" && presetPickerChannelId.value) {
    closePresetPicker();
  }
}

onMounted(() => {
  if (typeof window !== "undefined") {
    window.addEventListener("click", closeAutoMenu);
    window.addEventListener("keydown", onGlobalKeydown);
  }
});

onBeforeUnmount(() => {
  if (typeof window !== "undefined") {
    window.removeEventListener("click", closeAutoMenu);
    window.removeEventListener("keydown", onGlobalKeydown);
  }
});

const graphEditorOpen = ref(false);
const graphMetric = ref<"velocity" | "pitch">("velocity");
// Supports classic kinds ("sampler" | "synth" | "fm_synth") or "preset:<id>"
const newChannelSelection = ref<string>("sampler");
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

function getChannelBadge(channel: Channel): string {
  const preset = getChannelPreset(channel);
  if (preset) {
    return getCategoryMeta(preset.category).shortLabel;
  }
  return channel.kind === "fm_synth" ? "FM" : channel.kind;
}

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
  const sel = newChannelSelection.value;
  if (sel.startsWith("preset:")) {
    const preset = getInstrumentPresetById(sel.slice("preset:".length));
    if (preset) {
      daw.applyInstrumentPreset(preset);
      return;
    }
  }
  daw.addChannel(sel as ChannelKind);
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
):
  | { kind: "preset"; data: InstrumentPreset }
  | { kind: "sample"; data: StarterSample }
  | { kind: "asset"; data: AssetRecord }
  | null {
  const presetRaw = event.dataTransfer?.getData("application/x-musico-preset");
  if (presetRaw) {
    try {
      const parsed = JSON.parse(presetRaw) as { id?: string };
      const preset = getInstrumentPresetById(parsed.id);
      if (preset) {
        return { kind: "preset", data: preset };
      }
    } catch {
      return null;
    }
  }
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
  if (payload.kind === "preset") {
    daw.applyInstrumentPreset(payload.data, channelId);
  } else if (payload.kind === "sample") {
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
  if (payload.kind === "preset") {
    daw.applyInstrumentPreset(payload.data);
  } else if (payload.kind === "sample") {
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
          v-model="newChannelSelection"
          class="rack-select compact instrument-add-select"
          data-testid="new-channel-select"
          aria-label="New channel instrument"
        >
          <optgroup label="Classic Engines">
            <option value="sampler">Sampler</option>
            <option value="synth">Subtractive Synth</option>
            <option value="fm_synth">FM Synth</option>
          </optgroup>
          <optgroup v-for="group in toolbarPresetGroups" :key="group.id" :label="group.label">
            <option v-for="preset in group.presets" :key="preset.id" :value="`preset:${preset.id}`">
              {{ preset.name }}
            </option>
          </optgroup>
        </select>
        <button
          type="button"
          class="rack-chip accent"
          data-testid="add-channel-btn"
          @click="handleAddChannel"
        >
          + Channel
        </button>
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

          <label
            v-if="channel.kind === 'synth' || channel.kind === 'fm_synth'"
            class="dark-mini"
            :title="`${channel.name} sub-octave mix`"
          >
            Sub
            <input
              type="range"
              min="0"
              max="1"
              step="0.05"
              :value="channelDark(channel).subMix"
              :aria-label="`${channel.name} sub octave`"
              @input="
                daw.updateChannelDarkTone(channel.id, {
                  subMix: Number(($event.target as HTMLInputElement).value),
                })
              "
            />
          </label>
          <label
            v-if="channel.kind === 'synth' || channel.kind === 'fm_synth'"
            class="dark-mini"
            :title="`${channel.name} half-time mix`"
          >
            1/2
            <input
              type="range"
              min="0"
              max="1"
              step="0.05"
              :data-testid="`half-time-${channel.id}`"
              :value="channelDark(channel).halfTimeMix"
              :aria-label="`${channel.name} half time`"
              @input="
                daw.updateChannelDarkTone(channel.id, {
                  halfTimeMix: Number(($event.target as HTMLInputElement).value),
                })
              "
            />
          </label>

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
            :title="`Audition ${channel.name} (${getChannelBadge(channel)})`"
            @click="onChannelClick(channel)"
          >
            <span class="plate-name">{{ channel.name }}</span>
            <span class="plate-kind">{{ getChannelBadge(channel) }}</span>
          </button>

          <button
            type="button"
            class="swap-preset-btn"
            :data-testid="`swap-preset-btn-${channel.id}`"
            :title="`Swap instrument preset for ${channel.name}`"
            :aria-label="`Swap instrument preset for ${channel.name}`"
            @click.stop="openPresetPicker(channel)"
          >
            ⇄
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
        Drop an instrument or sample from the Browser, or click <strong>+ Channel</strong> to begin.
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
      Tip: Click <strong>⇄</strong> on any row or drag an instrument/sample from the
      <strong>Browser</strong> to swap its sound without losing notes. Right-click Volume/Pan to
      automate.
    </footer>

    <!-- Inline Instrument Preset Picker Modal -->
    <div
      v-if="presetPickerChannel"
      class="preset-picker-backdrop"
      data-testid="preset-picker-modal"
      @click.self="closePresetPicker"
    >
      <div class="preset-picker-dialog" role="dialog" aria-label="Choose Instrument Preset">
        <header class="picker-head">
          <div class="picker-title-wrap">
            <span class="picker-title">Swap Instrument</span>
            <span class="picker-sub">Channel: {{ presetPickerChannel.name }}</span>
          </div>
          <button type="button" class="picker-close" aria-label="Close" @click="closePresetPicker">
            ×
          </button>
        </header>

        <div class="picker-controls">
          <input
            v-model="pickerSearch"
            type="search"
            class="picker-search"
            data-testid="preset-picker-search"
            placeholder="Search presets (e.g. Grand Piano, Trap 808, Violin, Reese)..."
            aria-label="Search instrument presets"
          />
          <div class="picker-cats">
            <button
              type="button"
              class="picker-cat-btn"
              :class="{ active: pickerCategory === 'all' }"
              @click="pickerCategory = 'all'"
            >
              All ({{ BUILTIN_INSTRUMENT_PRESETS.length }})
            </button>
            <button
              v-for="cat in INSTRUMENT_CATEGORIES"
              :key="cat.id"
              type="button"
              class="picker-cat-btn"
              :class="{ active: pickerCategory === cat.id }"
              :style="{ '--cat-color': cat.color }"
              @click="pickerCategory = cat.id"
            >
              <span class="picker-dot" :style="{ background: cat.color }" />
              {{ cat.shortLabel }}
            </button>
          </div>
        </div>

        <div class="picker-list">
          <div
            v-for="preset in pickerPresets"
            :key="preset.id"
            class="picker-row"
            :class="{
              active: getChannelPreset(presetPickerChannel)?.id === preset.id,
            }"
            :data-testid="`picker-preset-${preset.id}`"
          >
            <button
              type="button"
              class="picker-audition"
              :title="`Audition ${preset.name}`"
              @click="daw.auditionInstrumentPreset(preset)"
            >
              <span class="picker-play" :style="{ color: preset.color }">▶</span>
            </button>
            <div class="picker-info" @click="selectPresetForChannel(preset)">
              <div class="picker-name-row">
                <span class="picker-name">{{ preset.name }}</span>
                <span class="picker-cat-tag">{{
                  getCategoryMeta(preset.category).shortLabel
                }}</span>
              </div>
              <div class="picker-desc">{{ preset.description }}</div>
            </div>
            <button type="button" class="picker-load-btn" @click="selectPresetForChannel(preset)">
              Load
            </button>
          </div>
          <p v-if="pickerPresets.length === 0" class="picker-empty">
            No presets match "{{ pickerSearch }}".
          </p>
        </div>
      </div>
    </div>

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

.instrument-add-select {
  max-width: 175px;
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
  grid-template-columns: 368px 1fr;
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
  gap: 0.26rem;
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
  width: 42px;
  accent-color: var(--daw-teal);
  cursor: pointer;
}

.mini-slider.pan {
  width: 36px;
  accent-color: var(--daw-sky);
}

.dark-mini {
  display: flex;
  align-items: center;
  gap: 2px;
  font-size: 9px;
  color: #c4b5d8;
}

.dark-mini input {
  width: 36px;
  accent-color: #a78bfa;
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
  font-size: 0.58rem;
  text-transform: uppercase;
  color: var(--daw-text-dim);
  flex-shrink: 0;
}

.swap-preset-btn {
  width: 22px;
  height: 22px;
  border-radius: 4px;
  border: 1px solid var(--daw-border);
  background: var(--daw-bg-deep);
  color: var(--daw-sky);
  font-size: 0.72rem;
  cursor: pointer;
  flex-shrink: 0;
  display: inline-flex;
  align-items: center;
  justify-content: center;
}

.swap-preset-btn:hover {
  border-color: var(--daw-sky);
  background: rgba(56, 189, 248, 0.16);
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

/* Inline Preset Picker Modal */
.preset-picker-backdrop {
  position: fixed;
  inset: 0;
  z-index: 70;
  background: rgba(5, 8, 14, 0.7);
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 1rem;
}

.preset-picker-dialog {
  width: 100%;
  max-width: 560px;
  max-height: 78vh;
  background: #121722;
  border: 1px solid #2b3548;
  border-radius: 10px;
  box-shadow: 0 18px 46px rgba(0, 0, 0, 0.65);
  display: flex;
  flex-direction: column;
  overflow: hidden;
}

.picker-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 0.65rem 0.85rem;
  background: #161c2a;
  border-bottom: 1px solid #242d3e;
}

.picker-title-wrap {
  display: flex;
  flex-direction: column;
  gap: 0.1rem;
}

.picker-title {
  font-size: 0.86rem;
  font-weight: 700;
  color: #f8fafc;
}

.picker-sub {
  font-size: 0.72rem;
  color: #94a3b8;
}

.picker-close {
  width: 26px;
  height: 26px;
  border-radius: 5px;
  border: 1px solid #2c374c;
  background: #0d1118;
  color: #cbd5e1;
  font-size: 0.95rem;
  cursor: pointer;
}

.picker-controls {
  padding: 0.6rem 0.85rem;
  display: flex;
  flex-direction: column;
  gap: 0.45rem;
  border-bottom: 1px solid #1f2737;
}

.picker-search {
  width: 100%;
  background: #0b0f17;
  border: 1px solid #2a3447;
  border-radius: 6px;
  color: #f1f5f9;
  padding: 0.38rem 0.6rem;
  font-size: 0.78rem;
}

.picker-search:focus {
  outline: none;
  border-color: #38bdf8;
}

.picker-cats {
  display: flex;
  flex-wrap: wrap;
  gap: 0.28rem;
}

.picker-cat-btn {
  display: inline-flex;
  align-items: center;
  gap: 0.26rem;
  padding: 0.2rem 0.5rem;
  border-radius: 999px;
  border: 1px solid #273145;
  background: #0d121c;
  color: #94a3b8;
  font-size: 0.7rem;
  font-weight: 600;
  cursor: pointer;
}

.picker-cat-btn.active {
  background: rgba(56, 189, 248, 0.16);
  border-color: var(--cat-color, #38bdf8);
  color: #f8fafc;
}

.picker-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
}

.picker-list {
  flex: 1;
  overflow-y: auto;
  padding: 0.5rem 0.75rem;
  display: flex;
  flex-direction: column;
  gap: 0.28rem;
}

.picker-row {
  display: flex;
  align-items: center;
  gap: 0.5rem;
  padding: 0.36rem 0.45rem;
  border-radius: 6px;
  border: 1px solid #1e2636;
  background: #0e131d;
}

.picker-row:hover {
  border-color: #33415a;
  background: #151c2b;
}

.picker-row.active {
  border-color: #2dd4bf;
  background: rgba(45, 212, 191, 0.08);
}

.picker-audition {
  width: 28px;
  height: 28px;
  border-radius: 5px;
  border: 1px solid #263144;
  background: #141b29;
  cursor: pointer;
  flex-shrink: 0;
  display: inline-flex;
  align-items: center;
  justify-content: center;
}

.picker-audition:hover {
  border-color: #38bdf8;
}

.picker-play {
  font-size: 0.7rem;
}

.picker-info {
  flex: 1;
  min-width: 0;
  cursor: pointer;
}

.picker-name-row {
  display: flex;
  align-items: center;
  gap: 0.4rem;
}

.picker-name {
  font-size: 0.78rem;
  font-weight: 600;
  color: #f1f5f9;
}

.picker-cat-tag {
  font-size: 0.6rem;
  text-transform: uppercase;
  padding: 0.06rem 0.32rem;
  border-radius: 3px;
  background: #1d2638;
  color: #94a3b8;
}

.picker-desc {
  font-size: 0.69rem;
  color: #8b98ad;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.picker-load-btn {
  padding: 0.24rem 0.55rem;
  border-radius: 5px;
  border: 1px solid rgba(45, 212, 191, 0.5);
  background: rgba(45, 212, 191, 0.14);
  color: #5eead4;
  font-size: 0.72rem;
  font-weight: 600;
  cursor: pointer;
  flex-shrink: 0;
}

.picker-load-btn:hover {
  background: rgba(45, 212, 191, 0.26);
}

.picker-empty {
  text-align: center;
  padding: 1.2rem;
  font-size: 0.78rem;
  color: #7c8aa0;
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

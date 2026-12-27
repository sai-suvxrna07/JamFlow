<template>
  <div class="mixer-view" data-testid="mixer-view">
    <!-- Console Strips Area -->
    <div class="mixer-console">
      <div class="mixer-toolbar">
        <div class="mixer-toolbar-left">
          <span class="mixer-title">Mixer Console</span>
          <span class="mixer-meta">Master + 16 Inserts · 6 FX Slots · DAG Sends</span>
        </div>
        <div class="mixer-toolbar-right">
          <button
            type="button"
            class="dark-mode-btn"
            data-testid="dark-mode-tone-btn"
            @click="daw.applyDarkModeTone()"
          >
            Dark Mode Tone
          </button>
          <span class="meter-legend">
            <span class="dot dot-rms"></span>RMS <span class="dot dot-peak"></span>Peak
          </span>
        </div>
      </div>

      <div class="mixer-strips-wrap">
        <!-- Pinned Master Strip (Insert 0) -->
        <div
          v-if="masterInsert"
          class="mixer-strip mixer-strip-master"
          :class="{ selected: daw.selectedMixerInsertIndex === 0, muted: masterInsert.muted }"
          data-testid="mixer-strip-0"
          @click="daw.selectMixerInsert(0)"
        >
          <div class="strip-header">
            <span class="strip-index master-badge">M</span>
            <span class="strip-name" :title="masterInsert.name">{{ masterInsert.name }}</span>
          </div>

          <div class="strip-routing-tag">OUT</div>

          <div class="strip-body">
            <canvas
              :ref="(el) => registerMeterCanvas(0, el as HTMLCanvasElement | null)"
              class="strip-meter-canvas"
              width="22"
              height="120"
            />
            <div class="strip-fader-wrap">
              <input
                type="range"
                class="strip-fader"
                min="0"
                max="1.5"
                step="0.01"
                :value="masterInsert.volume"
                aria-label="Master Volume"
                title="Drag to adjust · Right-click to create automation clip"
                @click.stop
                @contextmenu.prevent.stop="
                  openAutoMenu($event, {
                    name: 'Master Volume',
                    targetType: 'master',
                    targetId: '0',
                    paramPath: 'volume',
                    minVal: 0,
                    maxVal: 1.5,
                    initialValue: masterInsert.volume,
                  })
                "
                @input="
                  daw.updateMixerInsert(0, {
                    volume: Number(($event.target as HTMLInputElement).value),
                  })
                "
              />
            </div>
          </div>

          <div class="strip-db">{{ formatDb(masterInsert.volume) }}</div>

          <div class="strip-pan-row" @click.stop>
            <input
              type="range"
              class="strip-pan"
              min="-1"
              max="1"
              step="0.02"
              :value="masterInsert.pan"
              aria-label="Master Pan"
              title="Drag to pan · Right-click to create automation clip"
              @contextmenu.prevent.stop="
                openAutoMenu($event, {
                  name: 'Master Pan',
                  targetType: 'master',
                  targetId: '0',
                  paramPath: 'pan',
                  minVal: -1,
                  maxVal: 1,
                  initialValue: masterInsert.pan,
                })
              "
              @input="
                daw.updateMixerInsert(0, {
                  pan: Number(($event.target as HTMLInputElement).value),
                })
              "
            />
            <span class="strip-pan-label">{{ formatPan(masterInsert.pan) }}</span>
          </div>

          <div class="strip-actions" @click.stop>
            <button
              type="button"
              class="strip-led-btn"
              :class="{ active: masterInsert.muted }"
              title="Mute Master"
              @click="daw.updateMixerInsert(0, { muted: !masterInsert.muted })"
            >
              M
            </button>
            <span class="strip-fx-pill" :class="{ lit: masterInsert.effects_json.length > 0 }">
              FX {{ masterInsert.effects_json.length }}
            </span>
          </div>
        </div>

        <!-- Scrollable Insert Strips (1..16) -->
        <div class="mixer-inserts-scroll">
          <div
            v-for="ins in channelInserts"
            :key="ins.insert_index"
            class="mixer-strip"
            :class="{
              selected: daw.selectedMixerInsertIndex === ins.insert_index,
              muted: ins.muted,
              solo: ins.solo,
              'has-channels': routedChannelsByInsert(ins.insert_index).length > 0,
            }"
            :data-testid="`mixer-strip-${ins.insert_index}`"
            @click="daw.selectMixerInsert(ins.insert_index)"
          >
            <div class="strip-header">
              <span class="strip-index">{{ ins.insert_index }}</span>
              <span class="strip-name" :title="ins.name">{{ ins.name }}</span>
            </div>

            <div class="strip-routing-tag" :title="routedChannelsLabel(ins.insert_index)">
              {{ routedChannelsShort(ins.insert_index) }}
            </div>

            <div class="strip-body">
              <canvas
                :ref="(el) => registerMeterCanvas(ins.insert_index, el as HTMLCanvasElement | null)"
                class="strip-meter-canvas"
                width="22"
                height="120"
              />
              <div class="strip-fader-wrap">
                <input
                  type="range"
                  class="strip-fader"
                  min="0"
                  max="1.5"
                  step="0.01"
                  :value="ins.volume"
                  :data-testid="`mixer-fader-${ins.insert_index}`"
                  :aria-label="`Insert ${ins.insert_index} Volume`"
                  title="Drag to adjust · Right-click to create automation clip"
                  @click.stop
                  @contextmenu.prevent.stop="
                    openAutoMenu($event, {
                      name: `${ins.name} Volume`,
                      targetType: 'mixer_insert',
                      targetId: String(ins.insert_index),
                      paramPath: 'volume',
                      minVal: 0,
                      maxVal: 1.5,
                      initialValue: ins.volume,
                    })
                  "
                  @input="
                    daw.updateMixerInsert(ins.insert_index, {
                      volume: Number(($event.target as HTMLInputElement).value),
                    })
                  "
                />
              </div>
            </div>

            <div class="strip-db">{{ formatDb(ins.volume) }}</div>

            <div class="strip-pan-row" @click.stop>
              <input
                type="range"
                class="strip-pan"
                min="-1"
                max="1"
                step="0.02"
                :value="ins.pan"
                :aria-label="`Insert ${ins.insert_index} Pan`"
                title="Drag to pan · Right-click to create automation clip"
                @contextmenu.prevent.stop="
                  openAutoMenu($event, {
                    name: `${ins.name} Pan`,
                    targetType: 'mixer_insert',
                    targetId: String(ins.insert_index),
                    paramPath: 'pan',
                    minVal: -1,
                    maxVal: 1,
                    initialValue: ins.pan,
                  })
                "
                @input="
                  daw.updateMixerInsert(ins.insert_index, {
                    pan: Number(($event.target as HTMLInputElement).value),
                  })
                "
              />
              <span class="strip-pan-label">{{ formatPan(ins.pan) }}</span>
            </div>

            <div class="strip-actions" @click.stop>
              <button
                type="button"
                class="strip-led-btn"
                :class="{ active: ins.muted }"
                title="Mute Insert"
                @click="daw.updateMixerInsert(ins.insert_index, { muted: !ins.muted })"
              >
                M
              </button>
              <button
                type="button"
                class="strip-led-btn solo-btn"
                :class="{ active: ins.solo }"
                title="Solo Insert"
                @click="daw.updateMixerInsert(ins.insert_index, { solo: !ins.solo })"
              >
                S
              </button>
            </div>

            <div class="strip-badges">
              <span class="strip-fx-pill" :class="{ lit: ins.effects_json.length > 0 }">
                FX {{ ins.effects_json.length }}
              </span>
              <span v-if="ins.sends_json.length > 0" class="strip-send-pill">
                S{{ ins.sends_json.length }}
              </span>
            </div>
          </div>
        </div>
      </div>
    </div>

    <!-- Right-hand FX Rack & Sends Inspector -->
    <aside v-if="selectedInsert" class="mixer-inspector" data-testid="mixer-inspector">
      <div class="inspector-header">
        <div class="inspector-title-row">
          <span class="inspector-index-pill">
            {{
              selectedInsert.insert_index === 0 ? "MASTER" : `INS ${selectedInsert.insert_index}`
            }}
          </span>
          <input
            type="text"
            class="inspector-name-input"
            :value="selectedInsert.name"
            aria-label="Insert Name"
            @change="
              daw.updateMixerInsert(selectedInsert.insert_index, {
                name: ($event.target as HTMLInputElement).value,
              })
            "
          />
        </div>
        <div class="inspector-channel-list">
          <span v-if="selectedInsert.insert_index === 0">Master Output Bus</span>
          <span v-else-if="routedChannelsByInsert(selectedInsert.insert_index).length === 0">
            No channels routed (bus / send return)
          </span>
          <span v-else> Channels: {{ routedChannelsLabel(selectedInsert.insert_index) }} </span>
        </div>
        <div class="inspector-width-row">
          <label class="inspector-small-label">
            Stereo Width
            <span class="mono-val">{{ Math.round(selectedInsert.stereo_width * 100) }}%</span>
          </label>
          <input
            type="range"
            min="0"
            max="2"
            step="0.05"
            :value="selectedInsert.stereo_width"
            class="inspector-range"
            @input="
              daw.updateMixerInsert(selectedInsert.insert_index, {
                stereo_width: Number(($event.target as HTMLInputElement).value),
              })
            "
          />
        </div>
      </div>

      <section
        v-if="selectedInsert.insert_index === 0"
        class="inspector-section"
        data-testid="dark-tone-panel"
      >
        <div class="section-head">
          <span class="section-title">Dark Tone</span>
        </div>
        <label class="inspector-small-label">
          Cutoff
          <span class="mono-val">{{ Math.round(masterDark.cutoffHz) }} Hz</span>
        </label>
        <input
          type="range"
          min="400"
          max="12000"
          step="20"
          class="inspector-range"
          data-testid="dark-cutoff-slider"
          :value="masterDark.cutoffHz"
          @input="
            daw.updateMasterDarkTone({
              cutoffHz: Number(($event.target as HTMLInputElement).value),
            })
          "
        />
        <div class="dark-toggle-row">
          <label>
            <input
              type="checkbox"
              data-testid="dark-lfo-toggle"
              :checked="masterDark.lfoEnabled"
              @change="
                daw.updateMasterDarkTone({
                  lfoEnabled: ($event.target as HTMLInputElement).checked,
                })
              "
            />
            LFO breathe
          </label>
          <span class="mono-val">{{ masterDark.lfoRateHz.toFixed(2) }} Hz</span>
        </div>
        <input
          type="range"
          min="0"
          max="1200"
          step="10"
          class="inspector-range"
          aria-label="LFO depth"
          :value="masterDark.lfoDepthHz"
          @input="
            daw.updateMasterDarkTone({
              lfoDepthHz: Number(($event.target as HTMLInputElement).value),
            })
          "
        />
        <label class="inspector-small-label">
          Low-mid thicken
          <span class="mono-val">{{ masterDark.lowMidDb.toFixed(1) }} dB</span>
        </label>
        <input
          type="range"
          min="0"
          max="8"
          step="0.5"
          class="inspector-range"
          :value="masterDark.lowMidDb"
          @input="
            daw.updateMasterDarkTone({
              lowMidDb: Number(($event.target as HTMLInputElement).value),
            })
          "
        />
        <label class="inspector-small-label">
          Lo-fi
          <span class="mono-val">{{ Math.round(masterDark.lofi * 100) }}%</span>
        </label>
        <input
          type="range"
          min="0"
          max="1"
          step="0.02"
          class="inspector-range"
          data-testid="dark-lofi-slider"
          :value="masterDark.lofi"
          @input="
            daw.updateMasterDarkTone({ lofi: Number(($event.target as HTMLInputElement).value) })
          "
        />
        <label class="inspector-small-label">
          Reverb damp
          <span class="mono-val">{{ Math.round(masterDark.reverbDampHz) }} Hz</span>
        </label>
        <input
          type="range"
          min="1000"
          max="4000"
          step="50"
          class="inspector-range"
          data-testid="dark-reverb-damp-slider"
          :value="masterDark.reverbDampHz"
          @input="
            daw.updateMasterDarkTone({
              reverbDampHz: Number(($event.target as HTMLInputElement).value),
            })
          "
        />
        <div class="dark-preset-row">
          <button
            type="button"
            data-testid="dark-sweep-underwater"
            @click="daw.applyDarkSweepPreset('underwater-drop')"
          >
            Underwater → Drop
          </button>
          <button
            type="button"
            data-testid="dark-sweep-breathing"
            @click="daw.applyDarkSweepPreset('breathing')"
          >
            Breathing
          </button>
          <button
            type="button"
            data-testid="dark-sweep-manual"
            @click="daw.applyDarkSweepPreset('manual')"
          >
            Manual
          </button>
        </div>
      </section>

      <!-- FX Rack Section -->
      <section class="inspector-section" data-testid="fx-rack-section">
        <div class="section-head">
          <span class="section-title">FX Rack ({{ selectedInsert.effects_json.length }}/6)</span>
        </div>

        <div class="fx-add-row">
          <select
            v-model="newFxType"
            class="inspector-select"
            data-testid="add-fx-select"
            aria-label="Effect Type"
          >
            <optgroup
              v-for="group in fxCatalogGroups"
              :key="group.category"
              :label="group.category"
            >
              <option v-for="entry in group.entries" :key="entry.type" :value="entry.type">
                {{ entry.label }}
              </option>
            </optgroup>
          </select>
          <button
            type="button"
            class="inspector-add-btn"
            data-testid="add-fx-btn"
            :disabled="selectedInsert.effects_json.length >= 6"
            @click="handleAddEffect"
          >
            + Add FX
          </button>
        </div>

        <div v-if="selectedInsert.effects_json.length === 0" class="inspector-empty">
          No effects loaded. Add up to 6 effects in series.
        </div>

        <div class="fx-slot-list">
          <div
            v-for="(slot, idx) in selectedInsert.effects_json"
            :key="slot.id"
            class="fx-slot-card"
            :class="{ bypassed: !slot.enabled }"
            :data-testid="`fx-slot-${idx}`"
          >
            <div class="fx-slot-head">
              <button
                type="button"
                class="fx-enable-led"
                :class="{ on: slot.enabled }"
                :title="slot.enabled ? 'Bypass effect' : 'Enable effect'"
                @click="
                  daw.updateInsertEffect(selectedInsert.insert_index, slot.id, {
                    enabled: !slot.enabled,
                  })
                "
              />
              <span class="fx-slot-num">{{ idx + 1 }}</span>
              <span class="fx-slot-label">{{ getFxMeta(slot.type).label }}</span>
              <div class="fx-slot-controls">
                <button
                  type="button"
                  class="fx-icon-btn"
                  data-testid="fx-move-up"
                  title="Move FX Up"
                  :disabled="idx === 0"
                  @click="daw.moveInsertEffect(selectedInsert.insert_index, idx, idx - 1)"
                >
                  ▲
                </button>
                <button
                  type="button"
                  class="fx-icon-btn"
                  data-testid="fx-move-down"
                  title="Move FX Down"
                  :disabled="idx === selectedInsert.effects_json.length - 1"
                  @click="daw.moveInsertEffect(selectedInsert.insert_index, idx, idx + 1)"
                >
                  ▼
                </button>
                <button
                  type="button"
                  class="fx-icon-btn danger"
                  title="Remove FX"
                  @click="daw.removeInsertEffect(selectedInsert.insert_index, slot.id)"
                >
                  ×
                </button>
              </div>
            </div>

            <div class="fx-params">
              <div class="fx-param-row">
                <span class="fx-param-name">Mix</span>
                <input
                  type="range"
                  min="0"
                  max="1"
                  step="0.02"
                  :value="slot.wet"
                  class="fx-param-slider"
                  title="Right-click to create automation clip"
                  @contextmenu.prevent.stop="
                    openAutoMenu($event, {
                      name: `${selectedInsert.name} ${getFxMeta(slot.type).label} Mix`,
                      targetType: 'fx_slot',
                      targetId: `${selectedInsert.insert_index}:${slot.id}`,
                      paramPath: 'wet',
                      minVal: 0,
                      maxVal: 1,
                      initialValue: slot.wet,
                    })
                  "
                  @input="
                    daw.updateInsertEffect(selectedInsert.insert_index, slot.id, {
                      wet: Number(($event.target as HTMLInputElement).value),
                    })
                  "
                />
                <span class="fx-param-val">{{ Math.round(slot.wet * 100) }}%</span>
              </div>

              <div
                v-for="param in getFxMeta(slot.type).paramSpecs"
                :key="param.key"
                class="fx-param-row"
              >
                <span class="fx-param-name">{{ param.label }}</span>
                <template v-if="param.kind === 'select' && param.options">
                  <select
                    class="fx-param-select"
                    :value="String(slot.params[param.key] ?? param.defaultValue)"
                    :aria-label="`${getFxMeta(slot.type).label} ${param.label}`"
                    @change="
                      daw.updateInsertEffect(selectedInsert.insert_index, slot.id, {
                        params: {
                          [param.key]: ($event.target as HTMLSelectElement).value,
                        },
                      })
                    "
                  >
                    <option v-for="opt in param.options" :key="opt.value" :value="opt.value">
                      {{ opt.label }}
                    </option>
                  </select>
                  <span class="fx-param-val"></span>
                </template>
                <template v-else>
                  <input
                    type="range"
                    :min="param.min"
                    :max="param.max"
                    :step="param.step"
                    :value="Number(slot.params[param.key] ?? param.defaultValue)"
                    class="fx-param-slider"
                    title="Right-click to create automation clip"
                    @contextmenu.prevent.stop="
                      openAutoMenu($event, {
                        name: `${selectedInsert.name} ${getFxMeta(slot.type).label} ${param.label}`,
                        targetType: 'fx_slot',
                        targetId: `${selectedInsert.insert_index}:${slot.id}`,
                        paramPath: param.key,
                        minVal: param.min,
                        maxVal: param.max,
                        initialValue: Number(slot.params[param.key] ?? param.defaultValue),
                      })
                    "
                    @input="
                      daw.updateInsertEffect(selectedInsert.insert_index, slot.id, {
                        params: {
                          [param.key]: Number(($event.target as HTMLInputElement).value),
                        },
                      })
                    "
                  />
                  <span class="fx-param-val">
                    {{
                      formatParamVal(
                        Number(slot.params[param.key] ?? param.defaultValue),
                        param.unit,
                      )
                    }}
                  </span>
                </template>
              </div>
            </div>
          </div>
        </div>
      </section>

      <!-- Sends Section -->
      <section class="inspector-section" data-testid="sends-section">
        <div class="section-head">
          <span class="section-title">Sends Routing</span>
        </div>

        <div v-if="selectedInsert.insert_index === 0" class="inspector-empty">
          Master bus outputs directly to audio destination and cannot send to inserts.
        </div>

        <template v-else>
          <div class="send-add-row">
            <select
              v-model.number="newSendTarget"
              class="inspector-select"
              data-testid="send-target-select"
              aria-label="Send Target Insert"
            >
              <option
                v-for="target in sendTargetOptions"
                :key="target.insert_index"
                :value="target.insert_index"
              >
                Ins {{ target.insert_index }} · {{ target.name }}
              </option>
            </select>
            <button
              type="button"
              class="inspector-add-btn"
              data-testid="add-send-btn"
              @click="handleAddSend"
            >
              + Send
            </button>
          </div>

          <div
            v-if="daw.mixerSendError"
            class="send-error-banner"
            data-testid="send-cycle-error"
            role="alert"
          >
            {{ daw.mixerSendError }}
          </div>

          <div v-if="selectedInsert.sends_json.length === 0" class="inspector-empty">
            No active sends. Route to Insert 15 (Reverb) or 16 (Delay) for parallel FX.
          </div>

          <div class="send-list">
            <div
              v-for="send in selectedInsert.sends_json"
              :key="send.target_insert_index"
              class="send-row"
              :data-testid="`send-route-${send.target_insert_index}`"
            >
              <div class="send-row-head">
                <span class="send-target-label">
                  → Ins {{ send.target_insert_index }} ({{
                    getInsertName(send.target_insert_index)
                  }})
                </span>
                <button
                  type="button"
                  class="send-mode-btn"
                  :class="{ pre: send.pre_fader }"
                  title="Toggle Pre/Post Fader"
                  @click="
                    daw.setInsertSend(
                      selectedInsert.insert_index,
                      send.target_insert_index,
                      send.amount,
                      !send.pre_fader,
                    )
                  "
                >
                  {{ send.pre_fader ? "PRE" : "POST" }}
                </button>
                <button
                  type="button"
                  class="fx-icon-btn danger"
                  title="Remove Send"
                  @click="
                    daw.removeInsertSend(selectedInsert.insert_index, send.target_insert_index)
                  "
                >
                  ×
                </button>
              </div>
              <div class="fx-param-row">
                <span class="fx-param-name">Level</span>
                <input
                  type="range"
                  min="0"
                  max="1.25"
                  step="0.02"
                  :value="send.amount"
                  class="fx-param-slider"
                  @input="
                    daw.setInsertSend(
                      selectedInsert.insert_index,
                      send.target_insert_index,
                      Number(($event.target as HTMLInputElement).value),
                      send.pre_fader,
                    )
                  "
                />
                <span class="fx-param-val">{{ Math.round(send.amount * 100) }}%</span>
              </div>
            </div>
          </div>
        </template>
      </section>
    </aside>

    <!-- Floating Create Automation Clip Context Menu -->
    <div
      v-if="autoMenu"
      class="auto-context-menu"
      data-testid="mixer-auto-context-menu"
      :style="{ left: `${autoMenu.x}px`, top: `${autoMenu.y}px` }"
      @click.stop
    >
      <button
        type="button"
        class="auto-context-btn"
        data-testid="create-automation-clip-btn"
        @click="confirmCreateAutomationClip"
      >
        Create automation clip ({{ autoMenu.target.name }})
      </button>
    </div>

    <div v-if="autoNotice" class="mixer-auto-toast" data-testid="mixer-auto-notice">
      {{ autoNotice }}
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";

import type { AutomationTargetType, Channel, MixerEffectType, MixerInsert } from "../lib/api";
import { dawAudioEngine } from "../lib/audio/dawEngine";
import { linearToMeterNorm } from "../lib/audio/meterWorklet";
import {
  FX_CATALOG,
  FX_CATEGORY_ORDER,
  type FxCatalogEntry,
  type FxCategory,
} from "../lib/audio/mixerGraph";
import { readMasterDarkTone } from "../lib/audio/darkTone";
import { useDawStore } from "../stores/daw";

const daw = useDawStore();
const masterDark = computed(() => readMasterDarkTone(daw.mixerInserts));

interface AutoMenuTarget {
  name: string;
  targetType: AutomationTargetType;
  targetId: string;
  paramPath: string;
  minVal: number;
  maxVal: number;
  initialValue: number;
}

const autoMenu = ref<{ x: number; y: number; target: AutoMenuTarget } | null>(null);
const autoNotice = ref<string | null>(null);

function openAutoMenu(event: MouseEvent, target: AutoMenuTarget): void {
  autoMenu.value = { x: event.clientX, y: event.clientY, target };
}

function closeAutoMenu(): void {
  autoMenu.value = null;
}

function confirmCreateAutomationClip(): void {
  if (!autoMenu.value) return;
  const clip = daw.createAutomationClipForTarget(autoMenu.value.target);
  if (clip) {
    autoNotice.value = `Created automation clip "${clip.name}" on Playlist.`;
    window.setTimeout(() => {
      autoNotice.value = null;
    }, 3200);
  }
  autoMenu.value = null;
}

const newFxType = ref<MixerEffectType>("eq3");
const newSendTarget = ref<number>(15);

const fxCatalogGroups: Array<{ category: FxCategory; entries: FxCatalogEntry[] }> =
  FX_CATEGORY_ORDER.map((category) => ({
    category,
    entries: FX_CATALOG.filter((entry) => entry.category === category),
  })).filter((g) => g.entries.length > 0);

const masterInsert = computed<MixerInsert | null>(
  () => daw.mixerInserts.find((ins) => ins.insert_index === 0) ?? null,
);

const channelInserts = computed<MixerInsert[]>(() =>
  daw.mixerInserts
    .filter((ins) => ins.insert_index > 0)
    .sort((a, b) => a.insert_index - b.insert_index),
);

const selectedInsert = computed<MixerInsert | null>(() => daw.selectedMixerInsert);

const sendTargetOptions = computed<MixerInsert[]>(() =>
  channelInserts.value.filter(
    (ins) => !selectedInsert.value || ins.insert_index !== selectedInsert.value.insert_index,
  ),
);

function getFxMeta(type: MixerEffectType): FxCatalogEntry {
  return FX_CATALOG.find((entry) => entry.type === type) ?? FX_CATALOG[0]!;
}

function routedChannelsByInsert(insertIndex: number): Channel[] {
  return daw.channels.filter((ch) => ch.mixer_insert_index === insertIndex);
}

function routedChannelsShort(insertIndex: number): string {
  const list = routedChannelsByInsert(insertIndex);
  if (list.length === 0) return "—";
  if (list.length === 1) return list[0].name.slice(0, 7);
  return `${list.length} ch`;
}

function routedChannelsLabel(insertIndex: number): string {
  const list = routedChannelsByInsert(insertIndex);
  if (list.length === 0) return "Unassigned";
  return list.map((c) => c.name).join(", ");
}

function getInsertName(insertIndex: number): string {
  return (
    daw.mixerInserts.find((i) => i.insert_index === insertIndex)?.name ?? `Insert ${insertIndex}`
  );
}

function formatDb(vol: number): string {
  if (vol <= 0.001) return "-∞ dB";
  const db = 20 * Math.log10(vol);
  return `${db >= 0 ? "+" : ""}${db.toFixed(1)} dB`;
}

function formatPan(pan: number): string {
  if (Math.abs(pan) < 0.03) return "C";
  const pct = Math.round(Math.abs(pan) * 100);
  return pan < 0 ? `${pct}L` : `${pct}R`;
}

function formatParamVal(val: number, unit?: string): string {
  const rounded =
    Math.abs(val) >= 100 ? Math.round(val).toString() : val.toFixed(2).replace(/\.00$/, "");
  return unit ? `${rounded}${unit}` : rounded;
}

function handleAddEffect(): void {
  if (!selectedInsert.value) return;
  daw.addInsertEffect(selectedInsert.value.insert_index, newFxType.value);
}

function handleAddSend(): void {
  if (!selectedInsert.value) return;
  daw.setInsertSend(selectedInsert.value.insert_index, newSendTarget.value, 0.35, false);
}

// ── Canvas Stereo Peak/RMS Metering Loop ────────────────────────────────────
const meterCanvases = new Map<number, HTMLCanvasElement>();
const smoothedLevels = new Map<
  number,
  { peakL: number; peakR: number; rmsL: number; rmsR: number }
>();
let rafId: number | null = null;

function registerMeterCanvas(insertIndex: number, el: HTMLCanvasElement | null): void {
  if (el) {
    meterCanvases.set(insertIndex, el);
  } else {
    meterCanvases.delete(insertIndex);
  }
}

function drawMeterCanvas(
  canvas: HTMLCanvasElement,
  peakL: number,
  peakR: number,
  rmsL: number,
  rmsR: number,
): void {
  const ctx = canvas.getContext("2d");
  if (!ctx) return;

  const w = canvas.width;
  const h = canvas.height;
  ctx.clearRect(0, 0, w, h);

  // Dark meter background
  ctx.fillStyle = "#0b0e14";
  ctx.fillRect(0, 0, w, h);

  const grad = ctx.createLinearGradient(0, h, 0, 0);
  grad.addColorStop(0.0, "#10b981");
  grad.addColorStop(0.7, "#f59e0b");
  grad.addColorStop(1.0, "#ef4444");

  const barW = Math.floor((w - 6) / 2);
  const drawChannel = (x: number, peakNorm: number, rmsNorm: number) => {
    // Track groove
    ctx.fillStyle = "#161b26";
    ctx.fillRect(x, 2, barW, h - 4);

    const usableH = h - 4;
    const rmsH = Math.max(0, Math.min(usableH, rmsNorm * usableH));
    const peakY = 2 + usableH * (1 - Math.max(0, Math.min(1, peakNorm)));

    if (rmsH > 0.5) {
      ctx.fillStyle = grad;
      ctx.fillRect(x, h - 2 - rmsH, barW, rmsH);
    }

    if (peakNorm > 0.01) {
      ctx.fillStyle = peakNorm > 0.92 ? "#f87171" : "#f8fafc";
      ctx.fillRect(x, Math.max(2, Math.min(h - 4, peakY)), barW, 2);
    }
  };

  drawChannel(2, peakL, rmsL);
  drawChannel(4 + barW, peakR, rmsR);
}

function renderMetersFrame(): void {
  const playing = daw.isPlayingDaw;
  let anyVisible = false;
  for (const [idx, canvas] of meterCanvases.entries()) {
    const raw = playing
      ? dawAudioEngine.getMeterReading(idx)
      : { peakL: 0, peakR: 0, rmsL: 0, rmsR: 0 };

    const targetPeakL = linearToMeterNorm(raw.peakL);
    const targetPeakR = linearToMeterNorm(raw.peakR);
    const targetRmsL = linearToMeterNorm(raw.rmsL);
    const targetRmsR = linearToMeterNorm(raw.rmsR);

    const prev = smoothedLevels.get(idx) ?? { peakL: 0, peakR: 0, rmsL: 0, rmsR: 0 };
    const decay = playing ? 0.86 : 0.72;
    const next = {
      peakL: targetPeakL >= prev.peakL ? targetPeakL : prev.peakL * decay,
      peakR: targetPeakR >= prev.peakR ? targetPeakR : prev.peakR * decay,
      rmsL: targetRmsL >= prev.rmsL ? targetRmsL : prev.rmsL * decay,
      rmsR: targetRmsR >= prev.rmsR ? targetRmsR : prev.rmsR * decay,
    };
    if (next.peakL < 0.005) next.peakL = 0;
    if (next.peakR < 0.005) next.peakR = 0;
    if (next.rmsL < 0.005) next.rmsL = 0;
    if (next.rmsR < 0.005) next.rmsR = 0;
    smoothedLevels.set(idx, next);
    if (next.peakL + next.peakR + next.rmsL + next.rmsR > 0) {
      anyVisible = true;
    }

    drawMeterCanvas(canvas, next.peakL, next.peakR, next.rmsL, next.rmsR);
  }

  // Stop the perpetual rAF when idle/silent so the mixer tab can't pin the main thread.
  if (playing || anyVisible) {
    rafId = window.requestAnimationFrame(renderMetersFrame);
  } else {
    rafId = null;
  }
}

function ensureMeterLoop(): void {
  if (typeof window === "undefined") return;
  if (rafId === null) {
    rafId = window.requestAnimationFrame(renderMetersFrame);
  }
}

watch(
  () => daw.isPlayingDaw,
  (playing) => {
    if (playing) {
      ensureMeterLoop();
    }
  },
);

onMounted(() => {
  if (typeof window !== "undefined") {
    ensureMeterLoop();
    window.addEventListener("click", closeAutoMenu);
  }
});

onBeforeUnmount(() => {
  if (rafId !== null && typeof window !== "undefined") {
    window.cancelAnimationFrame(rafId);
    rafId = null;
  }
  if (typeof window !== "undefined") {
    window.removeEventListener("click", closeAutoMenu);
  }
});
</script>

<style scoped>
.mixer-view {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 300px;
  height: 100%;
  min-height: 0;
  background: var(--daw-bg-deep, #0d1016);
  color: var(--daw-text, #e6edf3);
  overflow: hidden;
}

.mixer-console {
  display: flex;
  flex-direction: column;
  min-width: 0;
  min-height: 0;
  border-right: 1px solid var(--daw-border, #262c38);
}

.mixer-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 6px 10px;
  background: var(--daw-bg-panel, #141821);
  border-bottom: 1px solid var(--daw-border, #262c38);
  flex-shrink: 0;
}

.mixer-toolbar-left {
  display: flex;
  align-items: baseline;
  gap: 8px;
}

.mixer-title {
  font-size: 12px;
  font-weight: 700;
  color: #f3f6fa;
}

.mixer-meta {
  font-size: 11px;
  color: #8b949e;
}

.meter-legend {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 10px;
  color: #9ba5b4;
}

.dot {
  display: inline-block;
  width: 7px;
  height: 7px;
  border-radius: 50%;
}

.dot-rms {
  background: #10b981;
}

.dot-peak {
  background: #f59e0b;
}

.mixer-strips-wrap {
  display: flex;
  flex: 1;
  min-height: 0;
  overflow: hidden;
}

.mixer-inserts-scroll {
  display: flex;
  flex: 1;
  min-width: 0;
  overflow-x: auto;
  overflow-y: hidden;
  padding: 6px;
  gap: 5px;
}

.mixer-strip {
  width: 74px;
  min-width: 74px;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 5px;
  padding: 6px 5px;
  background: #141923;
  border: 1px solid #232a36;
  border-radius: 5px;
  cursor: pointer;
  user-select: none;
  transition:
    border-color 0.12s ease,
    background 0.12s ease;
}

.mixer-strip:hover {
  border-color: #364154;
}

.mixer-strip.selected {
  border-color: #f97316;
  background: #191f2c;
  box-shadow: inset 0 0 0 1px rgba(249, 115, 22, 0.35);
}

.mixer-strip.muted {
  opacity: 0.65;
}

.mixer-strip-master {
  margin: 6px 0 6px 6px;
  border-color: #3a455a;
  background: #171c28;
  width: 82px;
  min-width: 82px;
}

.strip-header {
  width: 100%;
  display: flex;
  align-items: center;
  gap: 4px;
}

.strip-index {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 18px;
  height: 16px;
  padding: 0 3px;
  border-radius: 3px;
  background: #232a38;
  color: #cbd5e1;
  font-size: 10px;
  font-weight: 700;
  font-family: var(--daw-mono, ui-monospace, monospace);
}

.master-badge {
  background: #f97316;
  color: #0b0e14;
}

.strip-name {
  flex: 1;
  min-width: 0;
  font-size: 10px;
  font-weight: 600;
  color: #d6dde6;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.strip-routing-tag {
  width: 100%;
  text-align: center;
  font-size: 9px;
  color: #7e8b9c;
  background: #0f131b;
  border-radius: 3px;
  padding: 2px 3px;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.mixer-strip.has-channels .strip-routing-tag {
  color: #2dd4bf;
  background: rgba(45, 212, 191, 0.1);
}

.strip-body {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  flex: 1;
  min-height: 112px;
}

.strip-meter-canvas {
  width: 22px;
  height: 116px;
  border-radius: 3px;
  border: 1px solid #202735;
}

.strip-fader-wrap {
  display: flex;
  align-items: center;
  justify-content: center;
  width: 24px;
  height: 116px;
}

.strip-fader {
  writing-mode: vertical-lr;
  direction: rtl;
  width: 20px;
  height: 112px;
  accent-color: #f97316;
  cursor: ns-resize;
}

.strip-db {
  font-size: 9px;
  font-family: var(--daw-mono, ui-monospace, monospace);
  color: #9ba5b4;
}

.strip-pan-row {
  width: 100%;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 2px;
}

.strip-pan {
  width: 100%;
  accent-color: #38bdf8;
  height: 10px;
}

.strip-pan-label {
  font-size: 9px;
  color: #8b949e;
  font-family: var(--daw-mono, ui-monospace, monospace);
}

.strip-actions {
  width: 100%;
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 4px;
}

.strip-led-btn {
  width: 22px;
  height: 18px;
  border-radius: 3px;
  border: 1px solid #2c3545;
  background: #10141c;
  color: #8b949e;
  font-size: 10px;
  font-weight: 700;
  cursor: pointer;
}

.strip-led-btn.active {
  background: #ef4444;
  border-color: #ef4444;
  color: #0b0e14;
}

.strip-led-btn.solo-btn.active {
  background: #f59e0b;
  border-color: #f59e0b;
  color: #0b0e14;
}

.strip-badges {
  width: 100%;
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 3px;
}

.strip-fx-pill,
.strip-send-pill {
  font-size: 9px;
  padding: 1px 4px;
  border-radius: 3px;
  background: #10141c;
  color: #6b7687;
  font-family: var(--daw-mono, ui-monospace, monospace);
}

.strip-fx-pill.lit {
  background: rgba(56, 189, 248, 0.16);
  color: #38bdf8;
}

.strip-send-pill {
  background: rgba(167, 139, 250, 0.18);
  color: #a78bfa;
}

.dark-mode-btn {
  border: 1px solid #3f2a55;
  background: #1a1224;
  color: #e9d5ff;
  border-radius: 6px;
  padding: 4px 8px;
  font-size: 11px;
  cursor: pointer;
}

.dark-toggle-row,
.dark-preset-row {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  align-items: center;
  font-size: 11px;
  color: #c4b5d8;
}

.dark-preset-row button {
  border: 1px solid #3a3148;
  background: #16121d;
  color: #ddd6fe;
  border-radius: 5px;
  padding: 3px 6px;
  font-size: 10px;
  cursor: pointer;
}

/* Inspector */
.mixer-inspector {
  display: flex;
  flex-direction: column;
  min-height: 0;
  overflow-y: auto;
  background: #11151d;
  padding: 8px 10px;
  gap: 10px;
}

.inspector-header {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding-bottom: 8px;
  border-bottom: 1px solid #222936;
}

.inspector-title-row {
  display: flex;
  align-items: center;
  gap: 6px;
}

.inspector-index-pill {
  font-size: 10px;
  font-weight: 700;
  padding: 2px 6px;
  border-radius: 3px;
  background: #f97316;
  color: #0b0e14;
  font-family: var(--daw-mono, ui-monospace, monospace);
}

.inspector-name-input {
  flex: 1;
  min-width: 0;
  background: #0d1118;
  border: 1px solid #262e3d;
  border-radius: 4px;
  color: #f0f4f8;
  font-size: 12px;
  font-weight: 600;
  padding: 3px 6px;
}

.inspector-channel-list {
  font-size: 11px;
  color: #8b949e;
}

.inspector-width-row {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.inspector-small-label {
  display: flex;
  justify-content: space-between;
  font-size: 10px;
  color: #9ba5b4;
}

.mono-val {
  font-family: var(--daw-mono, ui-monospace, monospace);
  color: #e2e8f0;
}

.inspector-range {
  width: 100%;
  accent-color: #2dd4bf;
}

.inspector-section {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding-bottom: 8px;
  border-bottom: 1px solid #1f2633;
}

.section-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.section-title {
  font-size: 11px;
  font-weight: 700;
  text-transform: uppercase;
  letter-spacing: 0.04em;
  color: #cbd5e1;
}

.fx-add-row,
.send-add-row {
  display: flex;
  gap: 5px;
}

.inspector-select {
  flex: 1;
  min-width: 0;
  background: #0d1118;
  border: 1px solid #2a3344;
  border-radius: 4px;
  color: #e6edf3;
  font-size: 11px;
  padding: 4px 6px;
}

.inspector-add-btn {
  background: #f97316;
  border: none;
  border-radius: 4px;
  color: #0b0e14;
  font-size: 11px;
  font-weight: 700;
  padding: 4px 8px;
  cursor: pointer;
  white-space: nowrap;
}

.inspector-add-btn:disabled {
  opacity: 0.45;
  cursor: not-allowed;
}

.inspector-empty {
  font-size: 11px;
  color: #6e7a8c;
  padding: 4px 0;
}

.fx-slot-list,
.send-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.fx-slot-card,
.send-row {
  background: #161c27;
  border: 1px solid #252e3e;
  border-radius: 5px;
  padding: 6px 7px;
  display: flex;
  flex-direction: column;
  gap: 5px;
}

.fx-slot-card.bypassed {
  opacity: 0.55;
}

.fx-slot-head,
.send-row-head {
  display: flex;
  align-items: center;
  gap: 5px;
}

.fx-enable-led {
  width: 10px;
  height: 10px;
  border-radius: 50%;
  border: 1px solid #475569;
  background: #1e293b;
  cursor: pointer;
  padding: 0;
}

.fx-enable-led.on {
  background: #2dd4bf;
  border-color: #2dd4bf;
  box-shadow: 0 0 6px rgba(45, 212, 191, 0.7);
}

.fx-slot-num {
  font-size: 10px;
  font-family: var(--daw-mono, ui-monospace, monospace);
  color: #7e8b9c;
}

.fx-slot-label,
.send-target-label {
  flex: 1;
  min-width: 0;
  font-size: 11px;
  font-weight: 600;
  color: #e6edf3;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.fx-slot-controls {
  display: flex;
  align-items: center;
  gap: 2px;
}

.fx-icon-btn {
  background: #0f131b;
  border: 1px solid #283142;
  border-radius: 3px;
  color: #cbd5e1;
  font-size: 9px;
  width: 18px;
  height: 18px;
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  justify-content: center;
}

.fx-icon-btn:disabled {
  opacity: 0.35;
  cursor: not-allowed;
}

.fx-icon-btn.danger:hover {
  border-color: #ef4444;
  color: #f87171;
}

.fx-params {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.fx-param-row {
  display: grid;
  grid-template-columns: 54px minmax(0, 1fr) 44px;
  align-items: center;
  gap: 5px;
}

.fx-param-name {
  font-size: 10px;
  color: #94a3b8;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.fx-param-slider {
  width: 100%;
  accent-color: #38bdf8;
  height: 10px;
}

.fx-param-select {
  width: 100%;
  background: #0d1118;
  border: 1px solid #2a3344;
  border-radius: 3px;
  color: #e6edf3;
  font-size: 10px;
  padding: 2px 4px;
}

.fx-param-val {
  font-size: 9px;
  text-align: right;
  font-family: var(--daw-mono, ui-monospace, monospace);
  color: #cbd5e1;
}

.send-mode-btn {
  font-size: 9px;
  font-weight: 700;
  padding: 2px 5px;
  border-radius: 3px;
  border: 1px solid #334155;
  background: #0f172a;
  color: #94a3b8;
  cursor: pointer;
}

.send-mode-btn.pre {
  border-color: #a78bfa;
  color: #c4b5fd;
  background: rgba(167, 139, 250, 0.18);
}

.send-error-banner {
  background: rgba(239, 68, 68, 0.16);
  border: 1px solid rgba(239, 68, 68, 0.5);
  color: #fca5a5;
  border-radius: 4px;
  padding: 5px 7px;
  font-size: 11px;
}

.auto-context-menu {
  position: fixed;
  z-index: 60;
  background: #0f172a;
  border: 1px solid #38bdf8;
  border-radius: 6px;
  padding: 4px;
  box-shadow: 0 10px 28px rgba(0, 0, 0, 0.55);
}

.auto-context-btn {
  display: block;
  width: 100%;
  border: none;
  background: transparent;
  color: #e2e8f0;
  font-size: 11px;
  font-weight: 600;
  padding: 6px 10px;
  border-radius: 4px;
  cursor: pointer;
  text-align: left;
  white-space: nowrap;
}

.auto-context-btn:hover {
  background: rgba(56, 189, 248, 0.18);
  color: #f8fafc;
}

.mixer-auto-toast {
  position: fixed;
  right: 16px;
  bottom: 16px;
  z-index: 55;
  background: rgba(15, 23, 42, 0.96);
  border: 1px solid #a78bfa;
  color: #e9d5ff;
  border-radius: 6px;
  padding: 7px 12px;
  font-size: 12px;
  font-weight: 600;
  box-shadow: 0 8px 20px rgba(0, 0, 0, 0.45);
}
</style>

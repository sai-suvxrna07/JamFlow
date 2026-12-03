<script setup lang="ts">
import { computed, ref } from "vue";

import type { AssetRecord } from "../lib/api";
import {
  filterInstrumentPresets,
  INSTRUMENT_CATEGORIES,
  type InstrumentCategory,
  type InstrumentPreset,
} from "../lib/audio/presets";
import { type StarterSample, useDawStore } from "../stores/daw";

const daw = useDawStore();

const searchQuery = ref("");
const activeCategory = ref<InstrumentCategory | "all">("all");
const lastAuditionedPresetId = ref<string | null>(null);

const openSections = ref({
  instruments: true,
  starter: true,
  assets: true,
  patterns: true,
  shortcuts: false,
});

const normalizedQuery = computed(() => searchQuery.value.trim().toLowerCase());

const filteredPresets = computed(() =>
  filterInstrumentPresets(searchQuery.value, activeCategory.value),
);

const groupedPresets = computed(() => {
  const groups: Array<{
    id: InstrumentCategory;
    label: string;
    color: string;
    items: InstrumentPreset[];
  }> = [];
  for (const cat of INSTRUMENT_CATEGORIES) {
    const items = filteredPresets.value.filter((p) => p.category === cat.id);
    if (items.length > 0) {
      groups.push({ id: cat.id, label: cat.label, color: cat.color, items });
    }
  }
  return groups;
});

const filteredSamples = computed(() => {
  const q = normalizedQuery.value;
  if (!q) return daw.starterSamples;
  return daw.starterSamples.filter(
    (s) => s.name.toLowerCase().includes(q) || s.category.toLowerCase().includes(q),
  );
});

const groupedSamples = computed(() => {
  const groups: Record<string, StarterSample[]> = { drums: [], bass: [], melodic: [] };
  for (const sample of filteredSamples.value) {
    if (!groups[sample.category]) groups[sample.category] = [];
    groups[sample.category].push(sample);
  }
  return Object.entries(groups).filter(([, items]) => items.length > 0);
});

const filteredAssets = computed(() => {
  const q = normalizedQuery.value;
  if (!q) return daw.assets;
  return daw.assets.filter(
    (a) => a.storage_path.toLowerCase().includes(q) || a.source.toLowerCase().includes(q),
  );
});

const filteredPatterns = computed(() => {
  const q = normalizedQuery.value;
  if (!q) return daw.patterns;
  return daw.patterns.filter((p) => p.name.toLowerCase().includes(q));
});

function formatAssetName(asset: AssetRecord): string {
  return asset.storage_path.split("/").pop() || asset.id.slice(0, 8);
}

function onPresetDragStart(preset: InstrumentPreset, event: DragEvent): void {
  event.dataTransfer?.setData("application/x-musico-preset", JSON.stringify({ id: preset.id }));
  if (event.dataTransfer) {
    event.dataTransfer.effectAllowed = "copy";
  }
}

function onSampleDragStart(sample: StarterSample, event: DragEvent): void {
  event.dataTransfer?.setData("application/x-musico-sample", JSON.stringify(sample));
  if (event.dataTransfer) {
    event.dataTransfer.effectAllowed = "copy";
  }
}

function onAssetDragStart(asset: AssetRecord, event: DragEvent): void {
  event.dataTransfer?.setData("application/x-musico-asset", JSON.stringify(asset));
  if (event.dataTransfer) {
    event.dataTransfer.effectAllowed = "copy";
  }
}

function onPatternDragStart(patternId: string, event: DragEvent): void {
  event.dataTransfer?.setData("application/x-musico-pattern", JSON.stringify({ id: patternId }));
  if (event.dataTransfer) {
    event.dataTransfer.effectAllowed = "copy";
  }
}

function placePatternInFirstLane(patternId: string): void {
  const lane = daw.playlistLanes[0];
  if (!lane) return;
  const endBeat = lane.items.reduce((acc, it) => Math.max(acc, it.start_beat + it.length_beats), 0);
  daw.placePatternOnLane(lane.id, patternId, endBeat);
}

function auditionPreset(preset: InstrumentPreset): void {
  lastAuditionedPresetId.value = preset.id;
  daw.auditionInstrumentPreset(preset);
}

function swapSelectedChannelWithPreset(preset: InstrumentPreset): void {
  const targetId = daw.selectedChannel?.id;
  daw.applyInstrumentPreset(preset, targetId);
}

function auditionSample(sample: StarterSample): void {
  daw.auditionSample(sample.url);
}

function auditionAsset(asset: AssetRecord): void {
  if (asset.download_url) {
    daw.auditionSample(asset.download_url);
  }
}
</script>

<template>
  <div class="browser-panel">
    <div class="browser-search">
      <input
        v-model="searchQuery"
        type="search"
        class="search-input"
        data-testid="browser-search-input"
        placeholder="Search instruments, 808s, strings, samples..."
        aria-label="Search browser library"
      />
    </div>

    <div class="browser-tree">
      <!-- Built-in Instruments & Synth Sound Library -->
      <section class="tree-section" data-testid="browser-instruments-section">
        <button
          type="button"
          class="tree-toggle"
          @click="openSections.instruments = !openSections.instruments"
        >
          <span>{{ openSections.instruments ? "▾" : "▸" }} Instruments & Sounds</span>
          <span class="badge">{{ filteredPresets.length }}</span>
        </button>

        <div v-if="openSections.instruments" class="tree-body">
          <div
            class="category-pills"
            role="tablist"
            aria-label="Filter instruments by category"
            data-testid="browser-category-pills"
          >
            <button
              type="button"
              class="cat-pill"
              :class="{ active: activeCategory === 'all' }"
              data-testid="browser-cat-all"
              @click="activeCategory = 'all'"
            >
              All
            </button>
            <button
              v-for="cat in INSTRUMENT_CATEGORIES"
              :key="cat.id"
              type="button"
              class="cat-pill"
              :class="{ active: activeCategory === cat.id }"
              :data-testid="`browser-cat-${cat.id}`"
              :style="{ '--cat-color': cat.color }"
              @click="activeCategory = cat.id"
            >
              <span class="cat-dot" :style="{ background: cat.color }" />
              {{ cat.shortLabel }}
            </button>
          </div>

          <div v-for="group in groupedPresets" :key="group.id" class="sample-group">
            <div class="group-label">
              <span class="group-dot" :style="{ background: group.color }" />
              {{ group.label }}
            </div>
            <ul class="item-list">
              <li
                v-for="preset in group.items"
                :key="preset.id"
                class="tree-item preset-item"
                :class="{ playing: lastAuditionedPresetId === preset.id }"
                :data-testid="`browser-preset-${preset.id}`"
                draggable="true"
                @dragstart="onPresetDragStart(preset, $event)"
              >
                <button
                  type="button"
                  class="item-audition"
                  :title="`${preset.description} · Click to audition · Drag onto Channel Rack`"
                  @click="auditionPreset(preset)"
                >
                  <span class="play-icon" :style="{ color: preset.color }">▶</span>
                  <span class="item-name">{{ preset.name }}</span>
                </button>
                <button
                  v-if="daw.selectedChannel"
                  type="button"
                  class="item-swap"
                  :title="`Swap ${daw.selectedChannel.name} to ${preset.name}`"
                  :aria-label="`Swap selected channel to ${preset.name}`"
                  @click="swapSelectedChannelWithPreset(preset)"
                >
                  ⇄
                </button>
                <button
                  type="button"
                  class="item-add"
                  :title="`Add ${preset.name} to Channel Rack`"
                  :aria-label="`Add ${preset.name} to Channel Rack`"
                  @click="daw.applyInstrumentPreset(preset)"
                >
                  +
                </button>
              </li>
            </ul>
          </div>
          <p v-if="filteredPresets.length === 0" class="empty-note">
            No instruments match your filter.
          </p>
        </div>
      </section>

      <!-- Starter Sample Pack (CC0) -->
      <section class="tree-section">
        <button
          type="button"
          class="tree-toggle"
          @click="openSections.starter = !openSections.starter"
        >
          <span>{{ openSections.starter ? "▾" : "▸" }} Starter Packs (CC0)</span>
          <span class="badge">{{ filteredSamples.length }}</span>
        </button>

        <div v-if="openSections.starter" class="tree-body">
          <div v-for="[category, items] in groupedSamples" :key="category" class="sample-group">
            <div class="group-label">{{ category }}</div>
            <ul class="item-list">
              <li
                v-for="sample in items"
                :key="sample.id"
                class="tree-item"
                draggable="true"
                @dragstart="onSampleDragStart(sample, $event)"
              >
                <button
                  type="button"
                  class="item-audition"
                  :title="`Click to audition ${sample.name} · Drag onto Channel Rack`"
                  @click="auditionSample(sample)"
                >
                  <span class="play-icon">▶</span>
                  <span class="item-name">{{ sample.name }}</span>
                </button>
                <button
                  type="button"
                  class="item-add"
                  :title="`Add ${sample.name} to Channel Rack`"
                  :aria-label="`Add ${sample.name} to Channel Rack`"
                  @click="daw.applyStarterSample(sample)"
                >
                  +
                </button>
              </li>
            </ul>
          </div>
          <p v-if="filteredSamples.length === 0" class="empty-note">No starter samples match.</p>
        </div>
      </section>

      <!-- User Uploads & Stems -->
      <section class="tree-section">
        <button
          type="button"
          class="tree-toggle"
          @click="openSections.assets = !openSections.assets"
        >
          <span>{{ openSections.assets ? "▾" : "▸" }} Project Assets & Stems</span>
          <span class="badge">{{ filteredAssets.length }}</span>
        </button>

        <div v-if="openSections.assets" class="tree-body">
          <ul v-if="filteredAssets.length > 0" class="item-list">
            <li
              v-for="asset in filteredAssets"
              :key="asset.id"
              class="tree-item"
              draggable="true"
              @dragstart="onAssetDragStart(asset, $event)"
            >
              <button
                type="button"
                class="item-audition"
                :title="`Audition ${formatAssetName(asset)} · Drag onto Channel Rack`"
                @click="auditionAsset(asset)"
              >
                <span class="source-pill" :data-source="asset.source">{{ asset.source }}</span>
                <span class="item-name">{{ formatAssetName(asset) }}</span>
              </button>
              <button
                type="button"
                class="item-add"
                :title="`Load ${formatAssetName(asset)} into Channel Rack`"
                @click="daw.applyAssetSample(asset)"
              >
                +
              </button>
            </li>
          </ul>
          <p v-else class="empty-note">
            No uploaded audio or stems yet. Upload audio in AI Studio -> Stems.
          </p>
        </div>
      </section>

      <!-- Patterns -->
      <section class="tree-section">
        <button
          type="button"
          class="tree-toggle"
          @click="openSections.patterns = !openSections.patterns"
        >
          <span>{{ openSections.patterns ? "▾" : "▸" }} Patterns</span>
          <span class="badge">{{ filteredPatterns.length }}</span>
        </button>

        <div v-if="openSections.patterns" class="tree-body">
          <ul class="item-list">
            <li
              v-for="pat in filteredPatterns"
              :key="pat.id"
              class="tree-item"
              :class="{ current: daw.activePattern?.id === pat.id }"
              draggable="true"
              @dragstart="onPatternDragStart(pat.id, $event)"
            >
              <button
                type="button"
                class="item-audition"
                :title="`Select ${pat.name} · Drag onto Playlist`"
                @click="daw.selectPattern(pat.id)"
              >
                <span class="pat-dot" :style="{ background: pat.color }" />
                <span class="item-name">{{ pat.name }}</span>
                <span class="step-meta">{{ pat.step_count }}st</span>
              </button>
              <button
                type="button"
                class="item-add"
                :title="`Place ${pat.name} onto Playlist`"
                @click="placePatternInFirstLane(pat.id)"
              >
                +
              </button>
            </li>
          </ul>
          <button type="button" class="new-pat-btn" @click="daw.createPattern()">
            + New Pattern
          </button>
        </div>
      </section>

      <!-- Keyboard Shortcuts -->
      <section class="tree-section">
        <button
          type="button"
          class="tree-toggle"
          @click="openSections.shortcuts = !openSections.shortcuts"
        >
          <span>{{ openSections.shortcuts ? "▾" : "▸" }} Shortcuts</span>
        </button>

        <div v-if="openSections.shortcuts" class="tree-body">
          <dl class="shortcut-list">
            <div>
              <dt>Space</dt>
              <dd>Play / Stop</dd>
            </div>
            <div>
              <dt>L / M</dt>
              <dd>PAT-SONG / Click</dd>
            </div>
            <div>
              <dt>Ctrl+Z</dt>
              <dd>Undo / Redo</dd>
            </div>
            <div>
              <dt>Ctrl+S</dt>
              <dd>Save project</dd>
            </div>
            <div>
              <dt>F5–F10</dt>
              <dd>Toggle panels</dd>
            </div>
          </dl>
        </div>
      </section>
    </div>
  </div>
</template>

<style scoped>
.browser-panel {
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 0;
}

.browser-search {
  padding: 0.45rem;
  border-bottom: 1px solid var(--daw-border);
}

.search-input {
  width: 100%;
  background: var(--daw-bg-deep);
  border: 1px solid var(--daw-border);
  border-radius: 5px;
  color: var(--daw-text);
  padding: 0.3rem 0.5rem;
  font-size: 0.74rem;
}

.search-input:focus {
  outline: none;
  border-color: var(--daw-sky);
}

.browser-tree {
  flex: 1;
  overflow-y: auto;
  padding: 0.35rem 0.45rem;
  display: flex;
  flex-direction: column;
  gap: 0.45rem;
}

.tree-section {
  display: flex;
  flex-direction: column;
  gap: 0.25rem;
}

.tree-toggle {
  display: flex;
  align-items: center;
  justify-content: space-between;
  background: transparent;
  border: none;
  padding: 0.22rem 0.2rem;
  color: var(--daw-text-muted);
  font-size: 0.72rem;
  font-weight: 700;
  text-transform: uppercase;
  letter-spacing: 0.04em;
  cursor: pointer;
}

.tree-toggle:hover {
  color: var(--daw-text);
}

.badge {
  font-family: var(--daw-mono);
  font-size: 0.65rem;
  color: var(--daw-text-dim);
}

.tree-body {
  display: flex;
  flex-direction: column;
  gap: 0.35rem;
  padding-left: 0.2rem;
}

.category-pills {
  display: flex;
  flex-wrap: wrap;
  gap: 0.2rem;
  padding-bottom: 0.15rem;
}

.cat-pill {
  display: inline-flex;
  align-items: center;
  gap: 0.22rem;
  padding: 0.14rem 0.38rem;
  border-radius: 999px;
  border: 1px solid var(--daw-border);
  background: var(--daw-bg-deep);
  color: var(--daw-text-muted);
  font-size: 0.63rem;
  font-weight: 600;
  cursor: pointer;
}

.cat-pill:hover {
  color: var(--daw-text);
  border-color: var(--daw-border-strong);
}

.cat-pill.active {
  background: rgba(56, 189, 248, 0.16);
  border-color: var(--cat-color, var(--daw-sky));
  color: var(--daw-text);
}

.cat-dot,
.group-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  flex-shrink: 0;
}

.group-label {
  display: flex;
  align-items: center;
  gap: 0.28rem;
  font-size: 0.64rem;
  text-transform: uppercase;
  letter-spacing: 0.06em;
  color: var(--daw-text-dim);
  padding: 0.1rem 0.25rem;
}

.item-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 0.16rem;
}

.tree-item {
  display: flex;
  align-items: center;
  gap: 0.18rem;
  border-radius: 4px;
  border: 1px solid transparent;
  background: var(--daw-bg-deep);
}

.tree-item:hover {
  border-color: var(--daw-border);
  background: var(--daw-bg-hover);
}

.tree-item.current,
.tree-item.playing {
  border-color: var(--daw-teal);
}

.item-audition {
  flex: 1;
  min-width: 0;
  display: flex;
  align-items: center;
  gap: 0.35rem;
  padding: 0.24rem 0.35rem;
  background: transparent;
  border: none;
  color: var(--daw-text);
  font-size: 0.74rem;
  cursor: grab;
  text-align: left;
}

.play-icon {
  font-size: 0.6rem;
  color: var(--daw-sky);
  flex-shrink: 0;
}

.item-name {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  flex: 1;
}

.step-meta {
  font-family: var(--daw-mono);
  font-size: 0.64rem;
  color: var(--daw-text-dim);
}

.item-swap {
  width: 20px;
  height: 22px;
  border-radius: 3px;
  border: 1px solid var(--daw-border);
  background: transparent;
  color: var(--daw-sky);
  font-size: 0.7rem;
  cursor: pointer;
  flex-shrink: 0;
}

.item-swap:hover {
  background: rgba(56, 189, 248, 0.16);
  border-color: var(--daw-sky);
}

.item-add {
  width: 22px;
  height: 22px;
  border-radius: 3px;
  border: 1px solid var(--daw-border);
  background: transparent;
  color: var(--daw-teal);
  font-size: 0.8rem;
  font-weight: 700;
  cursor: pointer;
  margin-right: 0.2rem;
  flex-shrink: 0;
}

.item-add:hover {
  background: rgba(45, 212, 191, 0.16);
  border-color: var(--daw-teal);
}

.source-pill {
  font-size: 0.58rem;
  text-transform: uppercase;
  padding: 0.08rem 0.28rem;
  border-radius: 3px;
  background: rgba(167, 139, 250, 0.16);
  color: var(--daw-violet);
  flex-shrink: 0;
}

.pat-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  flex-shrink: 0;
}

.new-pat-btn {
  padding: 0.25rem 0.45rem;
  border-radius: 4px;
  border: 1px dashed var(--daw-border);
  background: transparent;
  color: var(--daw-teal);
  font-size: 0.72rem;
  cursor: pointer;
}

.new-pat-btn:hover {
  border-color: var(--daw-teal);
}

.empty-note {
  margin: 0.15rem 0.25rem;
  font-size: 0.72rem;
  color: var(--daw-text-dim);
}

.shortcut-list {
  margin: 0;
  display: flex;
  flex-direction: column;
  gap: 0.22rem;
  font-size: 0.7rem;
}

.shortcut-list > div {
  display: flex;
  justify-content: space-between;
  gap: 0.5rem;
}

.shortcut-list dt {
  font-family: var(--daw-mono);
  color: var(--daw-text);
}

.shortcut-list dd {
  margin: 0;
  color: var(--daw-text-dim);
}
</style>

import { createPinia, setActivePinia } from "pinia";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { Channel, Pattern } from "../lib/api";
import { dawAudioEngine } from "../lib/audio/dawEngine";
import { inspectWavBytes, renderDawToWavBytes } from "../lib/audio/offlineBounce";
import {
  buildPresetInstrumentJson,
  BUILTIN_INSTRUMENT_PRESETS,
  filterInstrumentPresets,
  getCategoryMeta,
  getChannelPreset,
  getChannelPresetId,
  getInstrumentPresetById,
  INSTRUMENT_CATEGORIES,
} from "../lib/audio/presets";
import { BUILTIN_STARTER_SAMPLES, createDefaultMixerInserts, useDawStore } from "../stores/daw";

describe("Built-in Instrument Preset Library", () => {
  it("contains rich coverage across all 6 requested categories with unique IDs", () => {
    expect(INSTRUMENT_CATEGORIES.map((c) => c.id)).toEqual([
      "pianos_keys",
      "bass_808",
      "strings_orchestral",
      "synths_guitars",
      "drums_perc",
      "fx_textures",
    ]);

    const ids = BUILTIN_INSTRUMENT_PRESETS.map((p) => p.id);
    expect(new Set(ids).size).toBe(ids.length);
    expect(BUILTIN_INSTRUMENT_PRESETS.length).toBeGreaterThanOrEqual(48);

    const byCategory = (cat: string) =>
      BUILTIN_INSTRUMENT_PRESETS.filter((p) => p.category === cat);
    // Pianos & Keys (7)
    expect(byCategory("pianos_keys").length).toBeGreaterThanOrEqual(7);
    // Sub-Bass & 808s (10)
    expect(byCategory("bass_808").length).toBeGreaterThanOrEqual(10);
    // Strings & Orchestral (7)
    expect(byCategory("strings_orchestral").length).toBeGreaterThanOrEqual(7);
    // Synths, Leads, Pads & Guitars (8)
    expect(byCategory("synths_guitars").length).toBeGreaterThanOrEqual(8);
    // Drums & Percussion (14)
    expect(byCategory("drums_perc").length).toBeGreaterThanOrEqual(12);
    // One-Shot FX & Textures (4)
    expect(byCategory("fx_textures").length).toBeGreaterThanOrEqual(4);

    // Every preset has valid MIDI root notes, category metadata, tags, and valid channelKind
    for (const preset of BUILTIN_INSTRUMENT_PRESETS) {
      expect(preset.rootNote).toBeGreaterThanOrEqual(12);
      expect(preset.rootNote).toBeLessThanOrEqual(108);
      expect(preset.tags.length).toBeGreaterThan(0);
      expect(getCategoryMeta(preset.category).id).toBe(preset.category);
      expect(["synth", "fm_synth", "drum_kit", "sampler"]).toContain(preset.channelKind);
    }

    // Key flagship instruments explicitly requested
    const expectedIds = [
      "grand-piano",
      "electric-rhodes",
      "wurlitzer",
      "lofi-felt-piano",
      "bright-pop-piano",
      "clav-harpsichord",
      "warm-organ",
      "pure-sine-sub",
      "trap-808",
      "saturated-808",
      "glide-808",
      "dark-reese-bass",
      "moog-analog-sub",
      "acid-303-bass",
      "punchy-fm-bass",
      "pluck-synth-bass",
      "picked-electric-bass",
      "solo-violin",
      "lush-string-ensemble",
      "deep-cello",
      "pizzicato-strings",
      "harp-pluck",
      "cinematic-brass",
      "ethereal-choir-pad",
      "supersaw-lead",
      "detuned-analog-lead",
      "warm-analog-pad",
      "dark-atmospheric-pad",
      "glass-bell-kalimba",
      "acoustic-guitar-pluck",
      "muted-funk-guitar",
      "arp-synth-pluck",
      "fx-riser",
      "fx-downlifter",
      "fx-sub-impact",
      "fx-vinyl-crackle",
    ];
    for (const id of expectedIds) {
      expect(getInstrumentPresetById(id), `Missing preset: ${id}`).not.toBeNull();
    }
  });

  it("filters presets accurately by category, name, description, and tags", () => {
    const bassOnly = filterInstrumentPresets("", "bass_808");
    expect(bassOnly.every((p) => p.category === "bass_808")).toBe(true);
    expect(bassOnly.length).toBe(10);

    const search808 = filterInstrumentPresets("808", "all");
    expect(search808.map((p) => p.id)).toEqual(
      expect.arrayContaining(["trap-808", "saturated-808", "glide-808"]),
    );

    const searchViolin = filterInstrumentPresets("bowed", "strings_orchestral");
    expect(searchViolin.map((p) => p.id)).toContain("solo-violin");

    const searchDrill = filterInstrumentPresets("drill", "drums_perc");
    expect(searchDrill.length).toBeGreaterThanOrEqual(2);
  });

  it("round-trips preset metadata cleanly and preserves legacy channel compatibility", () => {
    const preset = getInstrumentPresetById("electric-rhodes")!;
    const json = buildPresetInstrumentJson(preset);
    const channel: Channel = {
      id: "ch-preset",
      project_id: "proj-1",
      name: preset.name,
      kind: preset.channelKind,
      color: preset.color,
      instrument_json: json,
      asset_id: null,
      volume: 0.85,
      pan: 0,
      muted: false,
      solo: false,
      mixer_insert_index: 1,
      order: 0,
    };

    expect(getChannelPresetId(channel)).toBe("electric-rhodes");
    expect(getChannelPreset(channel)?.id).toBe("electric-rhodes");

    // Legacy channel without presetId returns null cleanly
    const legacy: Channel = {
      ...channel,
      id: "ch-legacy",
      kind: "sampler",
      instrument_json: {
        sampleUrl: "/samples/kick-punch.wav",
        sampleId: "kick-punch",
        rootNote: 60,
      },
    };
    expect(getChannelPresetId(legacy)).toBeNull();
    expect(getChannelPreset(legacy)).toBeNull();
  });

  it("preserves all legacy CC0 starter sample IDs untouched", () => {
    expect(BUILTIN_STARTER_SAMPLES.map((s) => s.id)).toEqual([
      "kick-punch",
      "kick-808",
      "snare-crisp",
      "clap-tight",
      "hat-closed",
      "hat-open",
      "perc-rim",
      "tom-low",
      "bass-808-c2",
      "pluck-c4",
    ]);
  });
});

describe("DAW store preset application, swapping, auditioning, and offline bounce", () => {
  beforeEach(() => {
    setActivePinia(createPinia());
  });

  function seedLocalProject() {
    const daw = useDawStore();
    daw.projectId = "proj-presets";
    const ch = daw.addChannel("synth", {
      name: "Lead Synth",
      instrument_json: { waveform: "sawtooth", rootNote: 60 },
    });
    const pat = daw.createPattern("Pattern 1");
    if (ch && pat) {
      daw.setStepActive(ch.id, 0, true);
      daw.setStepActive(ch.id, 4, true);
      daw.setChannelNotes(ch.id, [{ pitch: 60, start: 0, duration: 1, velocity: 0.9 }]);
    }
    return { daw, ch: ch! };
  }

  it("adds a new channel from a preset and swaps an existing channel while preserving steps/notes + undo", () => {
    const auditionSpy = vi
      .spyOn(dawAudioEngine, "auditionPreset")
      .mockImplementation(async () => {});
    const { daw, ch } = seedLocalProject();

    // Add a new channel from Grand Piano preset
    const added = daw.applyInstrumentPreset("grand-piano");
    expect(added).not.toBeNull();
    expect(added?.name).toBe("Grand Piano");
    expect(added?.instrument_json.presetId).toBe("grand-piano");
    expect(daw.channels.length).toBe(2);
    expect(auditionSpy).toHaveBeenCalledTimes(1);

    // Audition preset directly
    daw.auditionInstrumentPreset("solo-violin");
    expect(auditionSpy).toHaveBeenLastCalledWith(expect.objectContaining({ id: "solo-violin" }));

    // Swap original channel to Trap 808 without losing steps or MIDI notes
    const swapped = daw.applyInstrumentPreset("trap-808", ch.id);
    expect(swapped?.id).toBe(ch.id);
    expect(swapped?.name).toBe("Trap 808");
    expect(swapped?.instrument_json.presetId).toBe("trap-808");
    expect(daw.getStepsForChannel(ch.id)[0]?.active).toBe(true);
    expect(daw.getStepsForChannel(ch.id)[4]?.active).toBe(true);
    expect(daw.getNotesForChannel(ch.id).length).toBe(1);

    // Undo restores previous instrument on the channel
    expect(daw.undoDaw()).toBe(true);
    const restored = daw.channels.find((c) => c.id === ch.id);
    expect(restored?.name).toBe("Lead Synth");
    expect(restored?.instrument_json.presetId).toBeUndefined();

    // Unknown preset ID returns null safely without mutating state
    expect(daw.applyInstrumentPreset("nonexistent-preset-id")).toBeNull();

    auditionSpy.mockRestore();
  });

  it("renders preset channels (keys, 808 bass, strings, drums) to non-silent stereo WAV", async () => {
    const presetIds = ["grand-piano", "trap-808", "solo-violin", "kick-trap"];
    const channels: Channel[] = presetIds.map((id, idx) => {
      const preset = getInstrumentPresetById(id)!;
      return {
        id: `ch-${id}`,
        project_id: "proj-presets",
        name: preset.name,
        kind: preset.channelKind,
        color: preset.color,
        instrument_json: buildPresetInstrumentJson(preset),
        asset_id: null,
        volume: 0.85,
        pan: 0,
        muted: false,
        solo: false,
        mixer_insert_index: idx + 1,
        order: idx,
      };
    });

    const pat: Pattern = {
      id: "pat-1",
      project_id: "proj-presets",
      name: "Preset Bounce Test",
      color: "#38bdf8",
      length_beats: 4,
      step_count: 16,
      swing: 0,
      order: 0,
      channel_data: Object.fromEntries(
        channels.map((ch) => [
          ch.id,
          {
            steps: Array.from({ length: 16 }, (_, i) => ({
              active: i % 4 === 0,
              velocity: 0.85,
              pitch_offset: 0,
            })),
            notes: [],
          },
        ]),
      ),
    };

    const bytes = await renderDawToWavBytes({
      mode: "pat",
      bpm: 120,
      swing: 0,
      channels,
      patterns: [pat],
      activePattern: pat,
      playlistLanes: [],
      mixerInserts: createDefaultMixerInserts("proj-presets"),
    });

    const info = inspectWavBytes(bytes);
    expect(info.riff).toBe("RIFF");
    expect(info.wave).toBe("WAVE");
    expect(info.channels).toBe(2);
    expect(info.hasNonZeroAudio).toBe(true);
  });
});

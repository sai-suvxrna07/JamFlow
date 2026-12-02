import { createPinia, setActivePinia } from "pinia";
import { describe, expect, it } from "vitest";

import { useTimelineStore } from "../stores/timeline";

describe("Phase 4 stem tracks in timeline", () => {
  it("adds 4 separated 30s stems as playable audio tracks on the timeline", () => {
    setActivePinia(createPinia());
    const store = useTimelineStore();
    store.project = {
      id: "proj-1",
      owner_id: "user-1",
      title: "Stem Project",
      bpm: 120,
      key: "A minor",
      time_signature: "4/4",
      created_at: "2026-12-01T00:00:00Z",
      updated_at: "2026-12-01T00:00:00Z",
    };

    const stems = ["vocals", "drums", "bass", "other"].map((name, i) => ({
      name,
      asset_id: `asset-${i}`,
      storage_path: `user-1/stems/job-1/${name}.wav`,
      duration_s: 30.0,
      download_url: `/api/assets/asset-${i}/download`,
    }));

    const added = store.addStemTracksToTimeline(stems);
    expect(added).toHaveLength(4);
    expect(store.tracks).toHaveLength(4);
    expect(store.tracks.map((t) => t.name)).toEqual([
      "Stem: Vocals",
      "Stem: Drums",
      "Stem: Bass",
      "Stem: Other",
    ]);
    // 30s at 120 BPM = 60 beats.
    expect(store.tracks.every((t) => t.kind === "audio" && t.clips[0]?.length_beats === 60)).toBe(
      true,
    );
    expect(store.dirty).toBe(true);
  });
});

import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { createPinia, setActivePinia } from "pinia";
import { describe, expect, it } from "vitest";

import { createLevelMeterPainter, pickRecorderMimeType } from "../lib/vocalRecorder";
import { useTimelineStore } from "../stores/timeline";

describe("vocal recorder helpers", () => {
  it("picks a supported MediaRecorder mime type when available", () => {
    const original = globalThis.MediaRecorder;
    class FakeRecorder {
      static isTypeSupported(mime: string): boolean {
        return mime === "audio/webm;codecs=opus";
      }
    }
    // @ts-expect-error test double
    globalThis.MediaRecorder = FakeRecorder;
    expect(pickRecorderMimeType()).toBe("audio/webm;codecs=opus");
    globalThis.MediaRecorder = original;
  });

  it("throttles level-meter canvas draws instead of painting every call", () => {
    const ops: string[] = [];
    let now = 1_000;
    const originalNow = performance.now;
    performance.now = () => now;
    const canvas = {
      clientWidth: 120,
      clientHeight: 12,
      width: 0,
      height: 0,
      getContext() {
        return {
          setTransform() {
            ops.push("transform");
          },
          clearRect() {
            ops.push("clear");
          },
          fillRect() {
            ops.push("fill");
          },
          fillStyle: "",
        };
      },
    } as unknown as HTMLCanvasElement;

    try {
      const painter = createLevelMeterPainter(canvas);
      painter.resize();
      painter.draw(0.2); // background + bar => 2 fills
      now += 10; // within 33ms throttle window
      painter.draw(0.9);
      expect(ops.filter((op) => op === "fill").length).toBe(2);
      now += 40;
      painter.draw(0.5);
      expect(ops.filter((op) => op === "fill").length).toBe(4);
    } finally {
      performance.now = originalNow;
    }
  });
});

describe("timeline vocal + lyrics integration", () => {
  it("adds a vocal asset as an audio track and marks the project dirty", () => {
    setActivePinia(createPinia());
    const store = useTimelineStore();
    store.project = {
      id: "proj-1",
      owner_id: "user-1",
      title: "Vocal Project",
      bpm: 120,
      key: "C major",
      time_signature: "4/4",
      lyrics: null,
      created_at: "2026-12-07T00:00:00Z",
      updated_at: "2026-12-07T00:00:00Z",
    };

    const track = store.addVocalTrackToTimeline(
      {
        id: "asset-1",
        owner_id: "user-1",
        project_id: "proj-1",
        storage_path: "user-1/vocals/take.webm",
        type: "audio/webm",
        size_bytes: 2048,
        duration_s: 8,
        source: "vocal",
        created_at: "2026-12-07T00:00:00Z",
        download_url: "/api/assets/asset-1/download",
      },
      { name: "Vocals", localObjectUrl: "blob:vocal-take" },
    );

    expect(track.kind).toBe("audio");
    expect(store.tracks).toHaveLength(1);
    expect(store.tracks[0]?.clips[0]?.length_beats).toBe(16); // 8s @ 120 BPM
    expect(store.localAudioUrls[track.clips[0]!.id]).toBe("blob:vocal-take");
    expect(store.dirty).toBe(true);
  });

  it("updates project lyrics with history and length cap", () => {
    setActivePinia(createPinia());
    const store = useTimelineStore();
    store.project = {
      id: "proj-1",
      owner_id: "user-1",
      title: "Vocal Project",
      bpm: 100,
      key: "A minor",
      time_signature: "4/4",
      lyrics: null,
      created_at: "2026-12-07T00:00:00Z",
      updated_at: "2026-12-07T00:00:00Z",
    };

    store.updateProjectLyrics("  hello chorus  ");
    expect(store.project.lyrics).toBe("hello chorus");
    expect(store.dirty).toBe(true);

    store.updateProjectLyrics("x".repeat(12_000));
    expect(store.project.lyrics?.length).toBe(10_000);
  });
});

describe("vocal recorder freeze guard", () => {
  it("does not deep-watch analyser peaks into Vue reactive state every frame", () => {
    const source = readFileSync(resolve(__dirname, "../lib/vocalRecorder.ts"), "utf8");
    expect(source).toMatch(/peakPlain/);
    expect(source).toMatch(/minIntervalMs/);
    expect(source).not.toMatch(/ref\(peak/);
    expect(source).toMatch(/onLevel\?\.\(peak\)/);
  });
});

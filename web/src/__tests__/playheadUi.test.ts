import { describe, expect, it } from "vitest";

import { createPlayheadUiGate, DEFAULT_PLAYHEAD_UI_INTERVAL_MS } from "../lib/playheadUi";

describe("createPlayheadUiGate", () => {
  it("publishes the first tick immediately, then throttles until the interval elapses", () => {
    const gate = createPlayheadUiGate(50);
    expect(gate.shouldPublish(0)).toBe(true);
    expect(gate.shouldPublish(10)).toBe(false);
    expect(gate.shouldPublish(49)).toBe(false);
    expect(gate.shouldPublish(50)).toBe(true);
    expect(gate.shouldPublish(60)).toBe(false);
    expect(gate.shouldPublish(100)).toBe(true);
  });

  it("flush forces the next publish even inside the throttle window", () => {
    const gate = createPlayheadUiGate(100);
    expect(gate.shouldPublish(0)).toBe(true);
    expect(gate.shouldPublish(20)).toBe(false);
    gate.flush();
    expect(gate.shouldPublish(21)).toBe(true);
  });

  it("reset restores immediate-publish behavior", () => {
    const gate = createPlayheadUiGate(DEFAULT_PLAYHEAD_UI_INTERVAL_MS);
    expect(gate.shouldPublish(0)).toBe(true);
    expect(gate.shouldPublish(5)).toBe(false);
    gate.reset();
    expect(gate.shouldPublish(6)).toBe(true);
  });

  it("defaults to a 50ms UI publish interval", () => {
    expect(DEFAULT_PLAYHEAD_UI_INTERVAL_MS).toBe(50);
  });
});

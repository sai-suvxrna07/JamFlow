import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { describe, expect, it } from "vitest";

/**
 * Regression guard for the UI freeze that redrawing the full piano-roll canvas
 * on every transport tick caused in every browser.
 */
describe("PianoRoll freeze guard", () => {
  const source = readFileSync(resolve(__dirname, "../components/PianoRoll.vue"), "utf8");

  it("does not deep-watch the reactive playhead into a full canvas redraw", () => {
    expect(source).not.toMatch(/daw\.currentBeat[\s\S]{0,200}deep:\s*true/);
    expect(source).not.toMatch(/timeline\.playheadBeat[\s\S]{0,200}deep:\s*true/);
    expect(source).toMatch(/pr-playhead/);
    expect(source).toMatch(/getLivePlayheadBeat/);
    expect(source).toMatch(/startPlayheadOverlayLoop/);
  });
});

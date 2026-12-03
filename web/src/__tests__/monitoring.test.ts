import { describe, expect, it } from "vitest";

import { initMonitoring, scrubSecrets } from "../lib/monitoring";

describe("monitoring", () => {
  it("is a no-op without a DSN", async () => {
    expect(await initMonitoring({} as never, undefined)).toBe(false);
    expect(await initMonitoring({} as never, "   ")).toBe(false);
  });

  it("scrubs OAuth tokens, bearer tokens, and JWTs", () => {
    const scrubbed = scrubSecrets(
      "https://musico.app/#access_token=abc123&refresh_token=def456 Bearer xyz.uvw " +
        "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjMifQ.signature",
    );
    expect(scrubbed).not.toContain("abc123");
    expect(scrubbed).not.toContain("def456");
    expect(scrubbed).not.toContain("xyz.uvw");
    expect(scrubbed).not.toContain("eyJzdWIiOiIxMjMifQ");
  });
});

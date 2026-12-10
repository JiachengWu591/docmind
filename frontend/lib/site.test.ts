import { describe, expect, it } from "vitest";

import { SITE_NAME } from "./site";

// Placeholder test so CI has something to run; real tests (e.g. PDF/screen coordinate
// conversion for highlights) arrive with the features in P5.
describe("site", () => {
  it("has a name", () => {
    expect(SITE_NAME).toBe("docmind");
  });
});

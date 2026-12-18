import { describe, expect, it } from "vitest";

import { inPage, pagesOf, percent } from "./geometry";

describe("from the PDF to the screen", () => {
  const page = { width: 200, height: 100 };

  it("turns the page over: y grows upwards in a PDF and downwards on the screen", () => {
    // The same region as in backend/tests/test_geometry.py would be 10 points from the top.
    const box = inPage({ page: 1, x0: 20, y0: 70, x1: 120, y1: 90 }, page);
    expect(box).toEqual({ left: 10, top: 10, width: 50, height: 20 });
  });

  it("puts a region at the bottom of the page at the bottom", () => {
    const box = inPage({ page: 1, x0: 0, y0: 0, x1: 200, y1: 25 }, page);
    expect(box).toEqual({ left: 0, top: 75, width: 100, height: 25 });
  });

  it("never leaves the page", () => {
    const box = inPage({ page: 1, x0: -10, y0: -10, x1: 900, y1: 900 }, page);
    expect(box).toEqual({ left: 0, top: 0, width: 100, height: 100 });
  });

  it("names every page of a source once, in order", () => {
    const at = (p: number) => ({ page: p, x0: 0, y0: 0, x1: 1, y1: 1 });
    expect(pagesOf([at(7), at(7), at(8)])).toEqual([7, 8]);
    expect(percent(33.33333)).toBe("33.333%");
  });
});

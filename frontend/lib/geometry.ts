/**
 * Where a region is on a page that is shown on the screen.
 *
 * Regions come from the backend in PDF points, with the origin at the BOTTOM left of the page as
 * it is displayed and y growing upwards (backend/app/geometry.py). The screen has its origin at
 * the TOP left. This is the only place in the web page that converts. The result is in percent of
 * the page, so it fits whatever size the page is drawn in.
 */

export type Region = { page: number; x0: number; y0: number; x1: number; y1: number };
export type Size = { width: number; height: number };
export type Box = { left: number; top: number; width: number; height: number };

const clamp = (value: number) => Math.min(100, Math.max(0, value));

export function inPage(region: Region, page: Size): Box {
  const left = clamp((region.x0 / page.width) * 100);
  const right = clamp((region.x1 / page.width) * 100);
  const top = clamp(((page.height - region.y1) / page.height) * 100);
  const bottom = clamp(((page.height - region.y0) / page.height) * 100);
  return { left, top, width: right - left, height: bottom - top };
}

export const percent = (value: number) => `${Math.round(value * 1000) / 1000}%`;

/** The pages of a source, each once, in the order of its regions. */
export function pagesOf(regions: Region[]): number[] {
  return [...new Set(regions.map((region) => region.page))];
}

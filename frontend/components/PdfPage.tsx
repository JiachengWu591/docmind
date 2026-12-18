"use client";

import type { PDFDocumentProxy, RenderTask } from "pdfjs-dist";
import { useEffect, useRef, useState } from "react";

import { explainProblem } from "@/lib/errors";
import { inPage, percent, type Region } from "@/lib/geometry";
import type { Page } from "@/lib/types";

/** Sharper than this costs memory and nobody sees it. */
const MOST_PIXELS_PER_POINT = 2;

/** One page, at its full size from the start, but only drawn while it is near the screen. */
export function PdfPage({
  pdf,
  page,
  regions,
  width,
}: {
  pdf: PDFDocumentProxy | null;
  page: Page;
  regions: Region[];
  width: number;
}) {
  const holder = useRef<HTMLDivElement>(null);
  const canvas = useRef<HTMLCanvasElement>(null);
  const [near, setNear] = useState(false);
  const [broken, setBroken] = useState(false);

  useEffect(() => {
    const element = holder.current;
    if (!element) return;
    const watch = new IntersectionObserver(([entry]) => setNear(entry.isIntersecting), {
      root: element.closest(".pages"),
      rootMargin: "600px 0px",
    });
    watch.observe(element);
    return () => watch.disconnect();
  }, []);

  useEffect(() => {
    const surface = canvas.current;
    if (!pdf || !near || !surface || !width) return;
    let task: RenderTask | undefined;
    let gone = false;
    void (async () => {
      try {
        const found = await pdf.getPage(page.page);
        if (gone) return;
        const full = found.getViewport({ scale: 1 }).width;
        const sharp = Math.min(window.devicePixelRatio || 1, MOST_PIXELS_PER_POINT);
        const viewport = found.getViewport({ scale: (width * sharp) / full });
        surface.width = Math.round(viewport.width);
        surface.height = Math.round(viewport.height);
        task = found.render({ canvas: surface, viewport });
        await task.promise;
        if (!gone) setBroken(false);
      } catch {
        if (!gone) setBroken(true);
      }
    })();
    return () => {
      gone = true;
      task?.cancel();
    };
  }, [pdf, near, page.page, width]);

  return (
    <div className="page-holder">
      {page.problems.map((problem) => (
        <p key={problem} className="note small">
          第 {page.page} 页：{explainProblem(problem)}
        </p>
      ))}
      <div
        ref={holder}
        className="page"
        data-page={page.page}
        role="img"
        aria-label={`第 ${page.page} 页${regions.length ? "，有标出来的出处" : ""}`}
        style={{ width, aspectRatio: `${page.width} / ${page.height}` }}
      >
        {near && <canvas ref={canvas} />}
        {broken && <p className="bad">这一页显示不出来。</p>}
        {regions.map((region, index) => {
          const box = inPage(region, page);
          return (
            <div
              key={index}
              className="highlight"
              style={{
                left: percent(box.left),
                top: percent(box.top),
                width: percent(box.width),
                height: percent(box.height),
              }}
            />
          );
        })}
      </div>
    </div>
  );
}

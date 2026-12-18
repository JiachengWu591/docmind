"use client";

import type { PDFDocumentLoadingTask, PDFDocumentProxy } from "pdfjs-dist";
import { useEffect, useRef, useState, type FormEvent, type KeyboardEvent } from "react";

import * as api from "@/lib/api";
import { ApiError, explain, isOver } from "@/lib/errors";
import { inPage, pagesOf, type Region } from "@/lib/geometry";
import { gently } from "@/lib/hooks";
import { openPdf } from "@/lib/pdf";
import type { DocDetails } from "@/lib/types";

import { PdfPage } from "./PdfPage";
import { Plain } from "./Plain";

export type Shown = { id: string; filename: string; kind?: string; regions: Region[] };

const ZOOMS = [1, 1.25, 1.5, 2, 3];
/** Left free above a source, so that one sees what it belongs to. */
const ABOVE = 72;

/** The original: a PDF, or the one made from slides or a picture, with the source highlighted. */
export function Viewer({
  space,
  shown,
  onClose,
  onOver,
}: {
  space: string;
  shown: Shown;
  onClose: () => void;
  onOver: (error: unknown) => void;
}) {
  const [details, setDetails] = useState<DocDetails | null>(null);
  const [pdf, setPdf] = useState<PDFDocumentProxy | null>(null);
  const [problem, setProblem] = useState("");
  const [zoom, setZoom] = useState(0);
  const [room, setRoom] = useState(0);
  const [current, setCurrent] = useState(1);
  const pages = useRef<HTMLDivElement>(null);
  const title = useRef<HTMLHeadingElement>(null);

  useEffect(() => {
    let task: PDFDocumentLoadingTask | undefined;
    let gone = false;
    const stop = new AbortController();
    async function load() {
      try {
        setDetails(await api.documentDetails(space, shown.id, stop.signal));
        task = await openPdf(api.pdfAddress(space, shown.id));
        const opened = await task.promise;
        if (!gone) setPdf(opened);
      } catch (error) {
        if (gone) return;
        const status = (error as { status?: unknown }).status;
        // What pdf.js says about an answer that was no PDF.
        const known =
          error instanceof ApiError
            ? error
            : new ApiError(Number(status) || 0, status === 409 ? "PDF_NOT_READY" : "");
        if (isOver(known)) onOver(known);
        else setProblem(explain(known, "原文没有打开"));
      }
    }
    void load();
    return () => {
      gone = true;
      stop.abort();
      void task?.destroy();
    };
  }, [space, shown.id, onOver]);

  useEffect(() => {
    const element = pages.current;
    if (!element) return;
    const watch = new ResizeObserver(([entry]) => setRoom(Math.floor(entry.contentRect.width)));
    watch.observe(element);
    return () => watch.disconnect();
  }, []);

  function goTo(page: number, down = 0, smooth = false) {
    const element = pages.current?.querySelector<HTMLElement>(`[data-page="${page}"]`);
    if (!element || !pages.current) return;
    const top = element.offsetTop + (element.offsetHeight * down) / 100 - (down ? ABOVE : 8);
    pages.current.scrollTo({ top: Math.max(0, top), behavior: smooth ? gently() : "auto" });
  }

  function goToSource(page: number, smooth = false) {
    const region = shown.regions.find((one) => one.page === page);
    const size = details?.page_list.find((one) => one.page === page);
    if (region && size) goTo(page, Math.max(0.01, inPage(region, size).top), smooth);
  }

  const ready = Boolean(details && room);
  useEffect(() => {
    // To the first place of the source. The others are highlighted as well.
    if (ready && shown.regions.length) goToSource(shown.regions[0].page);
    // Again only when something else is opened, not when the page is made larger.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ready, shown]);

  useEffect(() => {
    title.current?.focus({ preventScroll: true });
  }, [shown]);

  function scrolled() {
    const box = pages.current;
    if (!box) return;
    const line = box.scrollTop + ABOVE + 24;
    let page = 1;
    for (const element of box.querySelectorAll<HTMLElement>("[data-page]")) {
      if (element.offsetTop > line) break;
      page = Number(element.dataset.page);
    }
    setCurrent(page);
  }

  function jump(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    goTo(Number(new FormData(event.currentTarget).get("page")));
  }

  function pressed(event: KeyboardEvent) {
    if (event.key === "Escape") onClose();
  }

  const list = details?.page_list ?? [];
  const places = pagesOf(shown.regions);
  return (
    <aside className="viewer" aria-label="原文" onKeyDown={pressed}>
      <div className="viewer-head">
        <h2 ref={title} tabIndex={-1}>
          <Plain text={shown.filename} className="name" />
        </h2>
        <button type="button" onClick={onClose}>
          关闭
        </button>
      </div>
      <div className="row tools between">
        <form onSubmit={jump} className="row">
          <label>
            第{" "}
            <input
              key={current}
              name="page"
              type="number"
              min={1}
              max={Math.max(1, list.length)}
              defaultValue={current}
              aria-label="页码，按回车跳过去"
            />
          </label>
          <span className="soft">/ {list.length || "…"} 页</span>
        </form>
        <span className="row">
          <button
            type="button"
            aria-label="缩小"
            disabled={zoom === 0}
            onClick={() => setZoom((value) => Math.max(0, value - 1))}
          >
            −
          </button>
          <span className="soft small">{Math.round(ZOOMS[zoom] * 100)}%</span>
          <button
            type="button"
            aria-label="放大"
            disabled={zoom === ZOOMS.length - 1}
            onClick={() => setZoom((value) => Math.min(ZOOMS.length - 1, value + 1))}
          >
            +
          </button>
        </span>
      </div>
      {places.length > 1 && (
        <div className="row tools" role="group" aria-label="这条出处跨了几页">
          <span className="soft small">这条出处在</span>
          {places.map((page) => (
            <button key={page} type="button" className="quiet" onClick={() => goToSource(page, true)}>
              第 {page} 页
            </button>
          ))}
        </div>
      )}
      {(shown.kind === "pptx" || shown.kind === "png" || shown.kind === "jpeg") && (
        <p className="soft small tools">
          显示的是由{shown.kind === "pptx" ? "幻灯片" : "图片"}转换出的 PDF，排版可能和原来有点不一样。
        </p>
      )}
      {problem && (
        <p role="alert" className="bad">
          {problem}
        </p>
      )}
      {/* Can have the keyboard, so that the arrow keys scroll it. */}
      <div ref={pages} className="pages" tabIndex={0} aria-label="原文的页面" onScroll={scrolled}>
        {!problem && !pdf && (
          <p role="status" className="soft">
            正在打开原文…
          </p>
        )}
        {room > 0 &&
          list.map((page) => (
            <PdfPage
              key={page.page}
              pdf={pdf}
              page={page}
              regions={shown.regions.filter((region) => region.page === page.page)}
              width={Math.floor(room * ZOOMS[zoom])}
            />
          ))}
      </div>
    </aside>
  );
}

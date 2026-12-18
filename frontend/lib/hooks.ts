"use client";

import { useCallback, useEffect, useState } from "react";

import * as api from "./api";
import { isOver } from "./errors";
import { isBusy, type Doc } from "./types";

/** How to scroll: not smoothly for those who asked their system for less movement. */
export const gently = (): ScrollBehavior =>
  window.matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth";

/** The time, every second while somebody is waiting for something. */
export function useNow(running: boolean): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!running) return;
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, [running]);
  return now;
}

const POLL_MS = 2500;
const IDLE_MS = 10_000;

/**
 * The documents of a space, read again and again while one of them is still being worked on.
 *
 * In a group also when nothing happens: others add and delete files, and whoever is no longer in
 * it should not go on seeing them until the next click. Not while the page is out of sight, but
 * at once when somebody comes back to it.
 */
export function useDocuments(space: string, shared: boolean, onError: (error: unknown) => void) {
  const [documents, setDocuments] = useState<Doc[] | null>(null);
  const [round, setRound] = useState(0);
  const refresh = useCallback(() => setRound((value) => value + 1), []);

  useEffect(() => {
    const stop = new AbortController();
    let timer: ReturnType<typeof setTimeout> | undefined;
    // Nothing is being worked on, so nobody is waiting for what comes.
    let idle = false;
    async function read() {
      clearTimeout(timer);
      if (idle && document.hidden) return;
      try {
        const found = await api.documents(space, stop.signal);
        setDocuments(found);
        idle = !found.some(isBusy);
      } catch (error) {
        if (stop.signal.aborted) return;
        // A computer that wakes up has no network for a moment. That is no news.
        if (!idle || isOver(error)) onError(error);
      }
      clearTimeout(timer);
      if (stop.signal.aborted || (idle && !shared)) return;
      timer = setTimeout(read, idle ? IDLE_MS : POLL_MS);
    }
    const back = () => {
      if (idle && shared && !document.hidden) void read();
    };
    document.addEventListener("visibilitychange", back);
    void read();
    return () => {
      document.removeEventListener("visibilitychange", back);
      stop.abort();
      clearTimeout(timer);
    };
  }, [space, shared, round, onError]);

  return { documents, refresh };
}

"use client";

import { useCallback, useEffect, useState } from "react";

import * as api from "./api";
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

/** The documents of a space, read again and again while one of them is still being worked on. */
export function useDocuments(space: string, onError: (error: unknown) => void) {
  const [documents, setDocuments] = useState<Doc[] | null>(null);
  const [round, setRound] = useState(0);
  const refresh = useCallback(() => setRound((value) => value + 1), []);

  useEffect(() => {
    const stop = new AbortController();
    let timer: ReturnType<typeof setTimeout> | undefined;
    async function read() {
      let again = true;
      try {
        const found = await api.documents(space, stop.signal);
        setDocuments(found);
        again = found.some(isBusy);
      } catch (error) {
        if (stop.signal.aborted) return;
        onError(error);
      }
      if (again && !stop.signal.aborted) timer = setTimeout(read, POLL_MS);
    }
    void read();
    return () => {
      stop.abort();
      clearTimeout(timer);
    };
  }, [space, round, onError]);

  return { documents, refresh };
}

"use client";

import { useCallback, useRef, useState } from "react";
import { flushSync } from "react-dom";

import * as api from "@/lib/api";
import { ApiError, explain, isOver } from "@/lib/errors";
import { useDocuments } from "@/lib/hooks";
import type { Citation, Doc, Me } from "@/lib/types";

import { Ask } from "./Ask";
import { Files } from "./Files";
import { unfinishedOf, type Asked } from "./Turn";
import { Viewer, type Shown } from "./Viewer";

/** One space: its files, the questions asked in it, and the document that is open. */
export function Desk({
  space,
  shared,
  me,
  left,
  onLeft,
  onFailed,
}: {
  space: string;
  /** Others are in it too. */
  shared: boolean;
  me: Me;
  left: number;
  onLeft: (questions: number) => void;
  onFailed: (error: unknown, space: string) => void;
}) {
  const failed = useCallback((error: unknown) => onFailed(error, space), [onFailed, space]);
  const { documents, refresh } = useDocuments(space, shared, failed);
  const [turns, setTurns] = useState<Asked[]>([]);
  const [shown, setShown] = useState<Shown | null>(null);
  const [source, setSource] = useState<Citation | null>(null);
  // Only matters on a narrow screen, where one of the two is seen at a time.
  const [tab, setTab] = useState<"ask" | "files">("ask");
  const next = useRef(1);
  const opener = useRef<Element | null>(null);

  async function ask(question: string, instead?: number) {
    const id = next.current++;
    const unfinished = unfinishedOf(documents ?? []);
    setTab("ask");
    const turn = { id, question, startedAt: Date.now(), unfinished };
    setTurns((all) => [...all.filter((old) => old.id !== instead), turn]);
    const finish = (result: Partial<Asked>) =>
      setTurns((all) => all.map((turn) => (turn.id === id ? { ...turn, ...result } : turn)));
    try {
      const answer = await api.ask(space, question);
      finish({ answer });
      onLeft(answer.questions_left);
    } catch (error) {
      if (isOver(error)) return failed(error);
      if (error instanceof ApiError && error.code === "DAILY_LIMIT") onLeft(0);
      finish({ problem: explain(error, "没有问到") });
    }
  }

  function open(next: Shown, from: Citation | null) {
    // Where the keyboard was, to go back there when the document is closed.
    opener.current = document.activeElement;
    setShown(next);
    setSource(from);
  }
  function close() {
    // At once: what is behind it cannot take the keyboard before it is visible again.
    flushSync(() => {
      setShown(null);
      setSource(null);
    });
    if (opener.current instanceof HTMLElement) opener.current.focus();
  }
  function toQuestion() {
    flushSync(() => setTab("ask"));
    document.querySelector<HTMLTextAreaElement>("[data-question]")?.focus();
  }
  const openDocument = (doc: Doc) =>
    open({ id: doc.id, filename: doc.filename, kind: doc.kind, regions: [] }, null);
  const openSource = (citation: Citation) =>
    open(
      {
        id: citation.document_id,
        filename: citation.filename,
        kind: documents?.find((doc) => doc.id === citation.document_id)?.kind,
        regions: citation.regions,
      },
      citation,
    );

  return (
    <div className={`desk show-${tab}${shown ? " reading" : ""}`}>
      <button type="button" className="skip" onClick={toQuestion}>
        跳到输入问题的地方
      </button>
      <nav aria-label="切换" className="tabs">
        <button type="button" aria-pressed={tab === "ask"} onClick={() => setTab("ask")}>
          提问
        </button>
        <button type="button" aria-pressed={tab === "files"} onClick={() => setTab("files")}>
          文件{documents?.length ? ` ${documents.length}` : ""}
        </button>
      </nav>
      <Files
        space={space}
        documents={documents}
        maxMb={me.max_upload_mb}
        onChange={refresh}
        onOpen={openDocument}
        onSummarize={(doc) => void ask(`总结《${doc.filename}》。`)}
        onOver={failed}
      />
      <Ask
        space={space}
        documents={documents ?? []}
        turns={turns}
        left={left}
        open={source}
        onAsk={(question, instead) => void ask(question, instead)}
        onOpen={openSource}
        onOver={failed}
      />
      {shown && (
        <Viewer
          key={shown.id}
          space={space}
          shown={shown}
          onClose={close}
          onOver={failed}
        />
      )}
    </div>
  );
}

"use client";

import { useRef, useState, type DragEvent } from "react";

import * as api from "@/lib/api";
import { explain, explainFailure, isOver } from "@/lib/errors";
import { useNow } from "@/lib/hooks";
import { duration, size } from "@/lib/text";
import { isBusy, type Doc } from "@/lib/types";

import { About } from "./About";
import { Confirm } from "./Confirm";
import { Plain } from "./Plain";

const KINDS = ".pdf,.pptx,.png,.jpg,.jpeg";

type Sending = { id: number; name: string; share: number; problem: string; stop: () => void };

/** Where a document is: waiting, being read, ready, or given up. */
export function statusText(doc: Doc, now: number, all: Doc[] = []): string {
  const waited = duration((now - Date.parse(doc.created_at)) / 1000);
  if (doc.status === "queued") {
    const before = all.filter((other) => isBusy(other) && other.created_at < doc.created_at);
    return `排队等处理，已等 ${waited}${before.length ? `，前面还有 ${before.length} 份` : ""}`;
  }
  if (doc.status === "processing") return `正在处理，已过 ${waited}`;
  if (doc.status === "failed") return `${explainFailure(doc.failure)}。`;
  const unit = doc.kind === "pptx" ? "张幻灯片" : "页";
  const pages = doc.kind === "png" || doc.kind === "jpeg" ? "图片" : `${doc.pages} ${unit}`;
  return `${pages} · ${size(doc.size_bytes)}`;
}

export function Files({
  space,
  documents,
  maxMb,
  onChange,
  onOpen,
  onSummarize,
  onOver,
}: {
  space: string;
  documents: Doc[] | null;
  maxMb: number;
  onChange: () => void;
  onOpen: (doc: Doc) => void;
  onSummarize: (doc: Doc) => void;
  onOver: (error: unknown) => void;
}) {
  const [sending, setSending] = useState<Sending[]>([]);
  const [over, setOver] = useState(false);
  const [deleting, setDeleting] = useState<Doc | null>(null);
  const [problem, setProblem] = useState("");
  const input = useRef<HTMLInputElement>(null);
  const next = useRef(1);
  const now = useNow((documents ?? []).some(isBusy));

  const patch = (id: number, change: Partial<Sending>) =>
    setSending((all) => all.map((item) => (item.id === id ? { ...item, ...change } : item)));
  const drop = (id: number) => setSending((all) => all.filter((item) => item.id !== id));

  async function send(files: File[]) {
    setProblem("");
    const items = files.map((file) => {
      const stop = new AbortController();
      const id = next.current++;
      return { file, stop, item: { id, name: file.name, share: 0, problem: "", stop: () => stop.abort() } };
    });
    setSending((all) => [...all, ...items.map(({ item }) => item)]);
    // One after the other, like the worker reads them.
    for (const { file, stop, item } of items) {
      if (stop.signal.aborted) {
        drop(item.id);
        continue;
      }
      if (file.size > maxMb * 1024 * 1024) {
        patch(item.id, { problem: `文件有 ${size(file.size)}，最多能传 ${maxMb} MB。` });
        continue;
      }
      try {
        await api.upload(space, file, (share) => patch(item.id, { share }), stop.signal);
        drop(item.id);
        onChange();
      } catch (error) {
        if (stop.signal.aborted) drop(item.id);
        else if (isOver(error)) return onOver(error);
        else patch(item.id, { problem: explain(error, "没有传上去") });
      }
    }
  }

  async function remove(doc: Doc) {
    setDeleting(null);
    setProblem("");
    try {
      await api.deleteDocument(space, doc.id);
    } catch (error) {
      if (isOver(error)) return onOver(error);
      setProblem(explain(error, "没有删掉"));
    }
    onChange();
  }

  function dropped(event: DragEvent) {
    event.preventDefault();
    setOver(false);
    void send([...event.dataTransfer.files]);
  }

  return (
    <section
      className={`files${over ? " over" : ""}`}
      aria-label="文件"
      onDragOver={(event) => {
        event.preventDefault();
        setOver(true);
      }}
      onDragLeave={() => setOver(false)}
      onDrop={dropped}
    >
      <button type="button" className="main wide" onClick={() => input.current?.click()}>
        传文件
      </button>
      <input
        ref={input}
        type="file"
        multiple
        accept={KINDS}
        hidden
        aria-label="选择要传的文件"
        onChange={(event) => {
          const files = [...(event.target.files ?? [])];
          event.target.value = ""; // the same file can be chosen again
          if (files.length) void send(files);
        }}
      />
      <p className="soft small">
        PDF、PPTX、PNG、JPG，每份最多 {maxMb} MB。
        <span className="mouse">也可以拖到这里。</span>
      </p>
      {problem && (
        <p role="alert" className="bad">
          {problem}
        </p>
      )}

      <ul className="list" aria-label="正在传的文件">
        {sending.map((item) => (
          <li key={item.id}>
            <Plain text={item.name} className="name" />
            {item.problem ? (
              <>
                <p role="alert" className="bad">
                  {item.problem}
                </p>
                <button type="button" className="quiet" onClick={() => drop(item.id)}>
                  知道了
                </button>
              </>
            ) : (
              <>
                <progress value={item.share} max={1} aria-label={`正在传 ${item.name}`} />
                <div className="row">
                  <span className="soft small">
                    {item.share === 0
                      ? "等着传"
                      : item.share < 1
                        ? `传了 ${Math.round(item.share * 100)}%`
                        : "传完了，正在检查"}
                  </span>
                  <button type="button" className="quiet" onClick={item.stop}>
                    取消
                  </button>
                </div>
              </>
            )}
          </li>
        ))}
      </ul>

      {documents === null ? (
        <p role="status" className="soft">
          正在读文件列表…
        </p>
      ) : documents.length === 0 && sending.length === 0 ? (
        <p className="soft">这里还没有文件。传一份课件、论文或者扫描件，处理完就能提问。</p>
      ) : (
        <ul className="list" aria-label="文件列表">
          {documents.map((doc) => (
            <li key={doc.id} className={doc.status === "failed" ? "failed" : ""}>
              <Plain text={doc.filename} className="name" />
              <p className="soft small" role={isBusy(doc) ? "status" : undefined} aria-live="off">
                {isBusy(doc) && <span className="spin" aria-hidden="true" />}
                {statusText(doc, now, documents)}
              </p>
              {doc.pages_with_problems > 0 && (
                <p className="note small">{doc.pages_with_problems} 页可能不完整，打开能看到是哪几页</p>
              )}
              <div className="row">
                {doc.status === "done" && (
                  <>
                    <button type="button" className="quiet" onClick={() => onSummarize(doc)}>
                      总结<span className="hide">《{doc.filename}》</span>
                    </button>
                    <button type="button" className="quiet" onClick={() => onOpen(doc)}>
                      打开<span className="hide">《{doc.filename}》</span>
                    </button>
                  </>
                )}
                {doc.can_delete && (
                  <button type="button" className="quiet" onClick={() => setDeleting(doc)}>
                    删除<span className="hide">《{doc.filename}》</span>
                  </button>
                )}
              </div>
            </li>
          ))}
        </ul>
      )}
      <About />

      {deleting && (
        <Confirm
          title="删除这份文件？"
          action="删除"
          no="不删"
          onYes={() => void remove(deleting)}
          onNo={() => setDeleting(null)}
        >
          <p>
            <Plain text={deleting.filename} className="name" />
          </p>
          <p>
            原文件、转换出的 PDF、读出来的文字和索引会一起删掉，不能恢复。别的空间里的同一份文件不受影响。
          </p>
        </Confirm>
      )}
    </section>
  );
}

"use client";

import { useEffect, useId, useRef, useState, type KeyboardEvent } from "react";

import { gently, useNow } from "@/lib/hooks";
import { QUESTION_LENGTH } from "@/lib/text";
import { isBusy, type Citation, type Doc } from "@/lib/types";

import { Turn, type Asked } from "./Turn";

/** Only near the end: before that nobody needs to think about it. */
function Left({ questions }: { questions: number }) {
  if (questions > 10) return null;
  return (
    <strong>
      {questions ? `今天还能问 ${questions} 次。` : "今天的提问次数用完了，北京时间 0 点重新算。"}
    </strong>
  );
}

export function Ask({
  space,
  documents,
  turns,
  onAsk,
  onOpen,
  onOver,
  left,
  open,
}: {
  space: string;
  documents: Doc[];
  turns: Asked[];
  /** The source that is shown next to the answers. */
  open: Citation | null;
  onAsk: (question: string, instead?: number) => void;
  onOpen: (citation: Citation) => void;
  onOver: (error: unknown) => void;
  /** How many more questions today. */
  left: number;
}) {
  const [draft, setDraft] = useState("");
  const waiting = turns.some((turn) => !turn.answer && !turn.problem);
  const now = useNow(waiting);
  const box = useRef<HTMLDivElement>(null);
  const id = useId();
  const ready = documents.filter((doc) => doc.status === "done").length;
  const busy = documents.filter(isBusy).length;

  const last = turns.at(-1);
  const answered = Boolean(last?.answer || last?.problem);
  useEffect(() => {
    const turn = box.current?.querySelector<HTMLElement>(".turn:last-of-type");
    if (!turn || !box.current) return;
    const seen = box.current.getBoundingClientRect();
    // Somebody who has gone back to read something else is left alone when the answer comes.
    if (answered && turn.getBoundingClientRect().top > seen.bottom) return;
    // A long answer is read from its beginning.
    const block = turn.offsetHeight > seen.height ? "start" : "end";
    turn.scrollIntoView({ block, behavior: gently() });
  }, [turns.length, answered]);

  function send() {
    const question = draft.trim();
    if (!question || waiting || !ready) return;
    setDraft("");
    onAsk(question);
  }

  function pressed(event: KeyboardEvent) {
    // While Chinese is being typed, Enter chooses the characters and must not send anything.
    if (event.key !== "Enter" || event.shiftKey || event.nativeEvent.isComposing) return;
    // On a phone there is no Shift, so Enter makes a new line and the button sends.
    if (window.matchMedia("(pointer: coarse)").matches) return;
    event.preventDefault();
    send();
  }

  return (
    <section className="ask" aria-label="提问">
      <div className="turns" ref={box}>
        {turns.length === 0 && (
          <div className="empty">
            <h2>问你的资料</h2>
            <p className="soft">
              {ready
                ? "中文、英文都行。想看整份文件讲了什么，写上文件名，例如“总结《第三章.pdf》”。资料里没有的，它会直接说没有。"
                : busy
                  ? "文件还在处理，处理完就能提问。扫描件要久一点。"
                  : "先传一份文件。"}
            </p>
          </div>
        )}
        {turns.map((turn) => (
          <Turn
            key={turn.id}
            asked={turn}
            space={space}
            documents={documents}
            now={now}
            open={open}
            onOpen={onOpen}
            onAgain={(question) => !waiting && onAsk(question)}
            onRetry={() => !waiting && onAsk(turn.question, turn.id)}
            onOver={onOver}
          />
        ))}
      </div>
      <form
        className="composer"
        onSubmit={(event) => {
          event.preventDefault();
          send();
        }}
      >
        {busy > 0 && ready > 0 && (
          <p className="note small" role="status">
            还有 {busy} 份文件没处理完，现在问，回答里不会有它们的内容。
          </p>
        )}
        <label htmlFor={`${id}q`} className="hide">
          问题
        </label>
        <textarea
          id={`${id}q`}
          data-question
          value={draft}
          rows={2}
          maxLength={QUESTION_LENGTH}
          placeholder={ready ? "输入问题" : "有处理好的文件才能提问"}
          aria-describedby={`${id}h`}
          onChange={(event) => setDraft(event.target.value)}
          onKeyDown={pressed}
        />
        <div className="row">
          <span id={`${id}h`} className="soft small">
            <span className="mouse">回车发送，Shift+回车换行。</span>
            问答只留在这个页面上，刷新就没有了。
            <Left questions={left} />
            {draft.length > QUESTION_LENGTH - 100 && ` 还能写 ${QUESTION_LENGTH - draft.length} 个字。`}
          </span>
          <button type="submit" className="main" disabled={waiting || !ready || !draft.trim()}>
            {waiting ? "正在写…" : "提问"}
          </button>
        </div>
      </form>
    </section>
  );
}

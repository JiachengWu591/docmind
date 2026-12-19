"use client";

import { useId, useState } from "react";

import * as api from "@/lib/api";
import { explain, isOver } from "@/lib/errors";
import type { Feedback as Said, Reason } from "@/lib/types";

const REASONS: [Reason, string][] = [
  ["wrong", "答错了"],
  ["incomplete", "没答全"],
  ["bad_source", "出处不对"],
  ["missed", "资料里有，却说没有"],
  ["other", "其他"],
];

/** What is sent: the words of the question only with permission (PROJECT_SPEC section 7). */
export function feedbackOf(
  useful: boolean,
  reason: Reason | null,
  share: boolean,
  question: string,
): Said {
  return {
    useful,
    reason: useful ? null : reason,
    share_question: share,
    question: share ? question : null,
  };
}

export function Feedback({
  space,
  answer,
  question,
  onOver,
}: {
  space: string;
  answer: string;
  question: string;
  onOver: (error: unknown) => void;
}) {
  const [useful, setUseful] = useState<boolean | null>(null);
  const [reason, setReason] = useState<Reason | null>(null);
  const [share, setShare] = useState(false);
  const [note, setNote] = useState<{ text: string; bad: boolean }>({ text: "", bad: false });
  const id = useId();

  async function say(next: { useful: boolean; reason: Reason | null; share: boolean }) {
    const before = { useful, reason, share };
    setUseful(next.useful);
    setReason(next.reason);
    setShare(next.share);
    try {
      const said = feedbackOf(next.useful, next.reason, next.share, question);
      await api.giveFeedback(space, answer, said);
      setNote({ text: "记下了，谢谢。", bad: false });
    } catch (error) {
      if (isOver(error)) return onOver(error);
      // What is shown is what is stored. For the box this matters most.
      setUseful(before.useful);
      setReason(before.reason);
      setShare(before.share);
      setNote({ text: explain(error, "没有记下"), bad: true });
    }
  }

  return (
    <div className="feedback">
      <div className="row" role="group" aria-label="这个回答有用吗">
        <button
          type="button"
          className="quiet"
          aria-pressed={useful === true}
          onClick={() => void say({ useful: true, reason: null, share })}
        >
          有用
        </button>
        <button
          type="button"
          className="quiet"
          aria-pressed={useful === false}
          onClick={() => void say({ useful: false, reason, share })}
        >
          没用
        </button>
        <span role="status" className={note.bad ? "bad small" : "soft small"}>
          {note.text}
        </span>
      </div>
      {useful === false && (
        <fieldset>
          <legend>哪里不好？（可以不选）</legend>
          {REASONS.map(([value, name]) => (
            <label key={value} className="choice">
              <input
                type="radio"
                name={`${id}r`}
                checked={reason === value}
                onChange={() => void say({ useful: false, reason: value, share })}
              />
              {name}
            </label>
          ))}
        </fieldset>
      )}
      {useful !== null && (
        <label className="choice">
          <input
            type="checkbox"
            checked={share}
            aria-describedby={`${id}s`}
            onChange={(event) => void say({ useful, reason, share: event.target.checked })}
          />
          <span>
            允许开发者查看这条问题
            <span id={`${id}s`} className="soft small block">
              勾上才会保存问题的原文，给装 docmind 的人看，回答和资料不保存。取消勾选就删掉；刷新页面以后就不能取消了。
            </span>
          </span>
        </label>
      )}
    </div>
  );
}

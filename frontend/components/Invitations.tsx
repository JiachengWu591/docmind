"use client";

import { useRef, useState, type FormEvent } from "react";

import { moment } from "@/lib/text";
import type { Invitation } from "@/lib/types";

/** A link that was made just now. It is shown once and cannot be looked up again. */
export type Made = { id: string; link: string };

const STATES: Record<Invitation["state"], string> = {
  open: "能用",
  used_up: "次数用完了",
  expired: "过期了",
  stopped: "停用了",
};

/** The links into a group, for its owner. */
export function Invitations({
  invitations,
  made,
  strangers,
  onMake,
  onRevoke,
}: {
  invitations: Invitation[];
  made: Made | null;
  /** Whether somebody without an account can register with a link of this owner. */
  strangers: boolean;
  onMake: (days: number, uses: number) => Promise<void>;
  onRevoke: (id: string) => void;
}) {
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    setBusy(true);
    await onMake(Number(form.get("days")), Number(form.get("uses")));
    setBusy(false);
  }

  return (
    <section className="part" aria-label="邀请链接">
      <h3>邀请链接</h3>
      <p className="soft small">
        {strangers
          ? "没有账号的人可以用它注册，有账号的人登录后直接加入。"
          : "只能请已经有账号的人。要请没有账号的人，得先让管理员给对方建账号，或者由管理员当组长来发链接。"}
      </p>
      <form onSubmit={submit} className="row">
        <select name="days" defaultValue={7} aria-label="多久以后过期">
          <option value={1}>1 天内有效</option>
          <option value={7}>7 天内有效</option>
          <option value={30}>30 天内有效</option>
        </select>
        <select name="uses" defaultValue={1} aria-label="最多几个人用">
          {[1, 5, 20, 50].map((uses) => (
            <option key={uses} value={uses}>
              最多 {uses} 人用
            </option>
          ))}
        </select>
        <button type="submit" className="main" disabled={busy}>
          生成链接
        </button>
      </form>
      {made && <NewLink key={made.id} link={made.link} />}
      {invitations.length > 0 && (
        <ul className="list" aria-label="发过的链接">
          {invitations.map((one) => (
            <li key={one.id}>
              <div className="row between">
                <span className={one.state === "open" ? "name" : "soft"}>{STATES[one.state]}</span>
                <button type="button" className="quiet" onClick={() => onRevoke(one.id)}>
                  {one.state === "open" ? "作废" : "不再显示"}
                  <span className="hide">：{moment(one.created_at)}生成的链接</span>
                </button>
              </div>
              <p className="soft small">
                用过 {one.uses} 次，最多 {one.max_uses} 次。{moment(one.created_at)} 生成，
                {moment(one.expires_at)} 过期。
              </p>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

function NewLink({ link }: { link: string }) {
  const [said, setSaid] = useState("");
  const field = useRef<HTMLInputElement>(null);

  async function copy() {
    field.current?.select();
    try {
      await navigator.clipboard.writeText(link);
      setSaid("复制好了。");
    } catch {
      // Without https the browser does not give the page the clipboard.
      setSaid("浏览器不让自动复制。链接已经选中，请按 Ctrl+C。");
    }
  }

  return (
    <div className="note made">
      <label>
        新的链接
        <input ref={field} readOnly value={link} onFocus={(event) => event.target.select()} />
      </label>
      <div className="row">
        <button type="button" onClick={() => void copy()}>
          复制
        </button>
        <span role="status" className="small">
          {said}
        </span>
      </div>
      <p className="small">
        只显示这一次。谁拿到都能用，所以只发给你要请的人，不要发到公开的地方。
      </p>
    </div>
  );
}

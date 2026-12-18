"use client";

import Link from "next/link";
import { useId, useState, type FormEvent } from "react";

import * as api from "@/lib/api";
import { ApiError, explain } from "@/lib/errors";

const LEAST = 12;

/** The link has the token after `#`, which the browser never sends anywhere (backend/app/cli.py). */
const tokenInAddress = () => new URLSearchParams(window.location.hash.slice(1)).get("token") ?? "";

export function ResetPassword() {
  const [problem, setProblem] = useState("");
  const [state, setState] = useState<"asking" | "busy" | "done">("asking");
  const ids = useId();

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const password = String(form.get("password"));
    if (password !== form.get("again")) return setProblem("两次输入的密码不一样。");
    setState("busy");
    setProblem("");
    try {
      await api.resetPassword(tokenInAddress(), password);
      // Used up now, so it should not stay in the history of the browser.
      window.history.replaceState(null, "", window.location.pathname);
      setState("done");
    } catch (error) {
      const refused = error instanceof ApiError && error.code === "RESET_PASSWORD_INVALID_PASSWORD";
      setProblem(
        refused ? `密码要 ${LEAST} 到 128 个字符，而且不能和邮箱一样。` : explain(error, "没有改成"),
      );
      setState("asking");
    }
  }

  return (
    <main className="door">
      <h1>设置新密码</h1>
      {state === "done" ? (
        <div className="card">
          <p role="status">改好了。以前的登录都已经失效。</p>
          <Link href="/" className="main">
            去登录
          </Link>
        </div>
      ) : (
        <form onSubmit={submit} className="card">
          {problem && (
            <p role="alert" className="bad">
              {problem}
            </p>
          )}
          <label htmlFor={`${ids}p`}>新密码，至少 {LEAST} 个字符</label>
          <input
            id={`${ids}p`}
            name="password"
            type="password"
            autoComplete="new-password"
            minLength={LEAST}
            maxLength={128}
            required
            autoFocus
          />
          <label htmlFor={`${ids}a`}>再输一次</label>
          <input id={`${ids}a`} name="again" type="password" autoComplete="new-password" required />
          <button type="submit" className="main" disabled={state === "busy"}>
            {state === "busy" ? "正在改…" : "改密码"}
          </button>
        </form>
      )}
    </main>
  );
}

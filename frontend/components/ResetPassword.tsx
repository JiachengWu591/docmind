"use client";

import Link from "next/link";
import { useState, type FormEvent } from "react";

import * as api from "@/lib/api";
import { explain } from "@/lib/errors";

import { chosen, DIFFERENT, NewPassword } from "./NewPassword";

/** The link has the token after `#`, which the browser never sends anywhere (backend/app/cli.py). */
const tokenInAddress = () => new URLSearchParams(window.location.hash.slice(1)).get("token") ?? "";

export function ResetPassword() {
  const [problem, setProblem] = useState("");
  const [state, setState] = useState<"asking" | "busy" | "done">("asking");

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const password = chosen(new FormData(event.currentTarget));
    if (password === null) return setProblem(DIFFERENT);
    setState("busy");
    setProblem("");
    try {
      await api.resetPassword(tokenInAddress(), password);
      // Used up now, so it should not stay in the history of the browser.
      window.history.replaceState(null, "", window.location.pathname);
      setState("done");
    } catch (error) {
      setProblem(explain(error, "没有改成"));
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
          <NewPassword label="新密码" focus />
          <button type="submit" className="main" disabled={state === "busy"}>
            {state === "busy" ? "正在改…" : "改密码"}
          </button>
        </form>
      )}
    </main>
  );
}

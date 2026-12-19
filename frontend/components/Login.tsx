"use client";

import { useId, useState, type FormEvent } from "react";

import * as api from "@/lib/api";
import { explain } from "@/lib/errors";

import { About } from "./About";

export function LoginForm({ note, onLogin }: { note: string; onLogin: () => void }) {
  const [problem, setProblem] = useState(note);
  const [busy, setBusy] = useState(false);
  const ids = useId();

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    setBusy(true);
    setProblem("");
    try {
      await api.login(String(form.get("email")).trim(), String(form.get("password")));
      onLogin();
    } catch (error) {
      setProblem(explain(error, "没有登录成功"));
      setBusy(false);
    }
  }

  return (
    <form onSubmit={submit} className="card">
      {problem && (
        <p role="alert" className="bad">
          {problem}
        </p>
      )}
      <label htmlFor={`${ids}e`}>邮箱</label>
      <input id={`${ids}e`} name="email" type="email" autoComplete="username" required autoFocus />
      <label htmlFor={`${ids}p`}>密码</label>
      <input
        id={`${ids}p`}
        name="password"
        type="password"
        autoComplete="current-password"
        required
      />
      <button type="submit" className="main" disabled={busy}>
        {busy ? "正在登录…" : "登录"}
      </button>
      <p className="soft small">忘了密码，请装 docmind 的人生成一个重设密码的链接。</p>
    </form>
  );
}

export function Login({ note, onLogin }: { note: string; onLogin: () => void }) {
  return (
    <main className="door">
      <h1>docmind</h1>
      <p className="soft">上传资料，直接提问。每个回答都标出在哪份文件、第几页。</p>
      <LoginForm note={note} onLogin={onLogin} />
      <p className="soft small below">没有账号？要有邀请链接才能注册，请向用 docmind 的人要一个。</p>
      <About />
    </main>
  );
}

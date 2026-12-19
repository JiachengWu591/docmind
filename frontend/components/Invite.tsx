"use client";

import Link from "next/link";
import { useCallback, useEffect, useId, useRef, useState, type FormEvent } from "react";

import * as api from "@/lib/api";
import { explain, isExpired } from "@/lib/errors";
import type { Me } from "@/lib/types";

import { About } from "./About";
import { LoginForm } from "./Login";
import { chosen, DIFFERENT, NewPassword } from "./NewPassword";
import { Plain } from "./Plain";

type Stage =
  | { name: "starting" }
  | { name: "incomplete" }
  | { name: "broken"; message: string }
  | { name: "out"; account: boolean; note: string }
  | { name: "in"; me: Me; problem: string };

/** Who will see what. Said before somebody joins, not after. */
function WhatOthersSee() {
  return (
    <p className="soft small">
      加入以后，小组里的人能看到你的邮箱，和你传到小组里的文件，看不到你的个人空间。装 docmind
      的人在自己的电脑上能看到所有文件。提问时，问题和找到的文字会发给 DeepSeek。
    </p>
  );
}

/** For whoever opens a link into a group (backend/app/invitations.py). */
export function Invite() {
  const [stage, setStage] = useState<Stage>({ name: "starting" });
  const [busy, setBusy] = useState(false);
  // The secret of the link. Only here: not in the address, not in anything the browser keeps.
  const token = useRef("");

  const start = useCallback(async () => {
    try {
      setStage({ name: "in", me: await api.me(), problem: "" });
    } catch (error) {
      if (isExpired(error)) setStage({ name: "out", account: false, note: "" });
      else setStage({ name: "broken", message: explain(error, "打不开") });
    }
  }, []);

  useEffect(() => {
    function take() {
      const found = new URLSearchParams(window.location.hash.slice(1)).get("token");
      if (found) {
        token.current = found;
        // Before anything else: whoever looks at the screen later finds nothing in the address.
        window.history.replaceState(null, "", window.location.pathname);
        void start();
      } else if (!token.current) setStage({ name: "incomplete" });
    }
    take();
    // Another link in the same tab only changes what is after `#`, and loads nothing.
    window.addEventListener("hashchange", take);
    return () => window.removeEventListener("hashchange", take);
  }, [start]);

  async function join() {
    setBusy(true);
    try {
      const group = await api.joinGroup(token.current);
      window.location.replace(`/#space=${group.id}`);
    } catch (error) {
      setBusy(false);
      const problem = explain(error, "没有加入");
      if (isExpired(error)) return setStage({ name: "out", account: true, note: problem });
      try {
        // After a login on this page it is not known yet who that is.
        setStage({ name: "in", me: await api.me(), problem });
      } catch {
        setStage({ name: "broken", message: problem });
      }
    }
  }

  async function changeAccount() {
    await api.logout().catch(() => undefined);
    void start();
  }

  return (
    <main className="door">
      <h1>加入小组</h1>
      {stage.name === "starting" && (
        <p role="status" className="soft">
          正在打开…
        </p>
      )}
      {stage.name === "incomplete" && (
        <div className="card">
          <p role="alert">
            这个地址里没有邀请。请重新点一次收到的链接，或者把链接完整地复制过来。刷新过页面，也要重新点一次。
          </p>
          <Link href="/" className="main">
            去首页
          </Link>
        </div>
      )}
      {stage.name === "broken" && (
        <div className="card">
          <p role="alert" className="bad">
            {stage.message}
          </p>
          <button type="button" className="main" onClick={() => void start()}>
            再试一次
          </button>
        </div>
      )}
      {stage.name === "in" && (
        <div className="card">
          {stage.problem && (
            <p role="alert" className="bad">
              {stage.problem}
            </p>
          )}
          <p>
            你登录的账号是 <Plain text={stage.me.email} className="name" />
          </p>
          <WhatOthersSee />
          <button type="button" className="main" disabled={busy} onClick={() => void join()}>
            {busy ? "正在加入…" : "用这个账号加入"}
          </button>
          <div className="row between">
            <button type="button" className="quiet" onClick={() => void changeAccount()}>
              换一个账号
            </button>
            <Link href="/">不加入，去首页</Link>
          </div>
        </div>
      )}
      {stage.name === "out" && (
        <>
          <div className="two" role="group" aria-label="有没有账号">
            {[false, true].map((account) => (
              <button
                key={String(account)}
                type="button"
                aria-pressed={stage.account === account}
                onClick={() => setStage({ name: "out", account, note: "" })}
              >
                {account ? "我有账号" : "我没有账号"}
              </button>
            ))}
          </div>
          {stage.account ? (
            <LoginForm key={stage.note} note={stage.note} onLogin={() => void join()} />
          ) : (
            <Register
              send={(email, password) => api.register(token.current, email, password)}
              onDone={() => void join()}
              onOnlyRegistered={() =>
                setStage({ name: "out", account: true, note: "账号建好了，请登录。" })
              }
            />
          )}
        </>
      )}
      <About />
    </main>
  );
}

function Register({
  send,
  onDone,
  onOnlyRegistered,
}: {
  send: (email: string, password: string) => Promise<void>;
  /** There is an account now, and it is logged in. */
  onDone: () => void;
  /** There is an account now, but the login did not work. */
  onOnlyRegistered: () => void;
}) {
  const [problem, setProblem] = useState("");
  const [busy, setBusy] = useState(false);
  const id = useId();

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const email = String(form.get("email")).trim();
    const password = chosen(form);
    if (password === null) return setProblem(DIFFERENT);
    setBusy(true);
    setProblem("");
    try {
      await send(email, password);
    } catch (error) {
      setProblem(explain(error, "没有注册成功"));
      return setBusy(false);
    }
    try {
      await api.login(email, password);
    } catch {
      return onOnlyRegistered();
    }
    onDone();
  }

  return (
    <form onSubmit={submit} className="card">
      {problem && (
        <p role="alert" className="bad">
          {problem}
        </p>
      )}
      <label htmlFor={id}>邮箱，以后用它登录</label>
      <input id={id} name="email" type="email" autoComplete="username" required autoFocus />
      <NewPassword label="密码" />
      <WhatOthersSee />
      <button type="submit" className="main" disabled={busy}>
        {busy ? "正在注册…" : "注册并加入"}
      </button>
    </form>
  );
}

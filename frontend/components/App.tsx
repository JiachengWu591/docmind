"use client";

import { useCallback, useEffect, useState } from "react";

import * as api from "@/lib/api";
import { explain, isExpired } from "@/lib/errors";
import type { Me } from "@/lib/types";

import { Login } from "./Login";
import { Workspace } from "./Workspace";

type Stage =
  | { name: "starting" }
  | { name: "out"; note: string }
  | { name: "broken"; message: string }
  | { name: "in"; me: Me };

export function App() {
  const [stage, setStage] = useState<Stage>({ name: "starting" });

  const start = useCallback(async () => {
    try {
      const me = await api.me();
      setStage({ name: "in", me });
    } catch (error) {
      if (isExpired(error)) setStage({ name: "out", note: "" });
      else setStage({ name: "broken", message: explain(error, "打不开") });
    }
  }, []);

  useEffect(() => {
    // The first thing a browser does here is to ask who is logged in.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void start();
  }, [start]);

  // Everything of the person, questions included, is gone from the page in the same moment.
  const leave = useCallback((note: string) => setStage({ name: "out", note }), []);

  if (stage.name === "starting") {
    return (
      <main className="door">
        <h1>docmind</h1>
        <p role="status" className="soft">
          正在打开…
        </p>
      </main>
    );
  }
  if (stage.name === "broken") {
    return (
      <main className="door">
        <h1>docmind</h1>
        <div className="card">
          <p role="alert" className="bad">
            {stage.message}
          </p>
          <button type="button" className="main" onClick={() => void start()}>
            再试一次
          </button>
        </div>
      </main>
    );
  }
  if (stage.name === "out") return <Login note={stage.note} onLogin={() => void start()} />;
  return <Workspace key={stage.me.id} me={stage.me} onLeave={leave} />;
}

"use client";

import { useCallback, useEffect, useState } from "react";

import * as api from "@/lib/api";
import { ApiError, explain, isExpired } from "@/lib/errors";
import type { Me, Space } from "@/lib/types";

import { Desk } from "./Desk";
import { Plain } from "./Plain";

export function Workspace({ me, onLeave }: { me: Me; onLeave: (note: string) => void }) {
  const [spaces, setSpaces] = useState<Space[]>([]);
  const [chosen, setChosen] = useState("");
  const [problem, setProblem] = useState("");

  const failed = useCallback(
    (error: unknown) => {
      if (isExpired(error)) onLeave(explain(new ApiError(401, "SESSION_EXPIRED"), ""));
      else setProblem(explain(error, "没有读到"));
    },
    [onLeave],
  );

  useEffect(() => {
    api
      .spaces()
      .then((found) => {
        setSpaces(found);
        setChosen((space) => space || (found[0]?.id ?? ""));
      })
      .catch(failed);
  }, [failed]);

  async function leave() {
    try {
      await api.logout();
    } catch (error) {
      if (!isExpired(error)) return setProblem(explain(error, "没有退出"));
    }
    onLeave("");
  }

  return (
    <div className="frame">
      <header>
        <h1>docmind</h1>
        {spaces.length > 1 ? (
          <label>
            <span className="hide">空间</span>
            <select value={chosen} onChange={(event) => setChosen(event.target.value)}>
              {spaces.map((space) => (
                <option key={space.id} value={space.id}>
                  {space.kind === "group" ? `小组：${space.name}` : space.name}
                </option>
              ))}
            </select>
          </label>
        ) : (
          <span className="soft">{spaces[0]?.name}</span>
        )}
        <span className="who soft small">
          <Plain text={me.email} />
        </span>
        <button type="button" className="quiet" onClick={() => void leave()}>
          退出
        </button>
      </header>
      {problem && (
        <p role="alert" className="bad bar">
          {problem}{" "}
          <button type="button" className="quiet" onClick={() => setProblem("")}>
            知道了
          </button>
        </p>
      )}
      {/* Another space is another desk: nothing of the one before stays. */}
      {chosen && <Desk key={chosen} space={chosen} me={me} onFailed={failed} />}
    </div>
  );
}

"use client";

import { useCallback, useEffect, useState } from "react";

import * as api from "@/lib/api";
import { ApiError, explain, isExpired, isGone } from "@/lib/errors";
import type { Me, Space } from "@/lib/types";

import { Desk } from "./Desk";
import { Groups } from "./Groups";
import { Plain } from "./Plain";

export function Workspace({ me, onLeave }: { me: Me; onLeave: (note: string) => void }) {
  const [spaces, setSpaces] = useState<Space[]>([]);
  const [chosen, setChosen] = useState("");
  const [left, setLeft] = useState(me.questions_left);
  const [groups, setGroups] = useState(false);
  const [problem, setProblem] = useState("");
  // The personal space comes first. It is also where one lands when a group is gone.
  const current = spaces.find((space) => space.id === chosen) ?? spaces.at(0);

  const failed = useCallback(
    (error: unknown, space?: string) => {
      if (isExpired(error)) return onLeave(explain(new ApiError(401, "SESSION_EXPIRED"), ""));
      setProblem(explain(error, "没有读到"));
      if (!isGone(error)) return;
      // In the same moment: files, answers and the open document of the group leave the page.
      setGroups(false);
      setSpaces((all) => all.filter((one) => one.id !== space));
    },
    [onLeave],
  );

  const read = useCallback(
    async (go?: string | null) => {
      try {
        setSpaces(await api.spaces());
        if (go) setChosen(go);
      } catch (error) {
        failed(error);
      }
    },
    [failed],
  );

  useEffect(() => {
    // Whoever has just joined a group lands in it (components/Invite.tsx).
    const go = new URLSearchParams(window.location.hash.slice(1)).get("space");
    if (go) window.history.replaceState(null, "", window.location.pathname);
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void read(go);
  }, [read]);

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
            <select value={current?.id} onChange={(event) => setChosen(event.target.value)}>
              {spaces.map((space) => (
                <option key={space.id} value={space.id}>
                  {space.kind === "group" ? `小组：${space.name}` : space.name}
                </option>
              ))}
            </select>
          </label>
        ) : (
          <span className="soft">{current?.name}</span>
        )}
        <button type="button" onClick={() => setGroups(true)} disabled={!current}>
          小组
        </button>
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
      {current && (
        <Desk
          key={current.id}
          space={current.id}
          shared={current.kind === "group"}
          me={me}
          left={left}
          onLeft={setLeft}
          onFailed={failed}
        />
      )}
      {groups && current && (
        <Groups
          space={current}
          me={me}
          onClose={() => setGroups(false)}
          onSpaces={(go) => void read(go)}
          onOver={(error) => failed(error, current.id)}
        />
      )}
    </div>
  );
}

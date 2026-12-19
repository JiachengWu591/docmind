"use client";

import { useCallback, useEffect, useId, useState, type FormEvent } from "react";

import * as api from "@/lib/api";
import { explain, isOver } from "@/lib/errors";
import type { Invitation, Me, Member, Space } from "@/lib/types";

import { Confirm } from "./Confirm";
import { Dialog } from "./Dialog";
import { Invitations, type Made } from "./Invitations";
import { Plain } from "./Plain";

/** The group one is in, and how to start one. */
export function Groups({
  space,
  me,
  onClose,
  onSpaces,
  onOver,
}: {
  space: Space;
  me: Me;
  onClose: () => void;
  /** The list of spaces is another one now. With an id: go there. */
  onSpaces: (go?: string) => void;
  onOver: (error: unknown) => void;
}) {
  const group = space.kind === "group";
  return (
    <Dialog title="小组" className="panel" onClose={onClose}>
      <div className="row between">
        <h2>
          小组
          {group && (
            <>
              ：<Plain text={space.name} />
            </>
          )}
        </h2>
        <button type="button" onClick={onClose}>
          关闭
        </button>
      </div>
      {group ? (
        <OneGroup
          key={space.id}
          space={space}
          me={me}
          onSpaces={onSpaces}
          onLeft={() => {
            onClose();
            onSpaces();
          }}
          onOver={onOver}
        />
      ) : (
        <p>个人空间在网页上只有你自己能看。想和别人一起用一批资料，就建一个小组，再请他们进来。</p>
      )}
      <NewGroup another={group} onMade={onSpaces} onOver={onOver} />
    </Dialog>
  );
}

function NewGroup({
  another,
  onMade,
  onOver,
}: {
  another: boolean;
  onMade: (id: string) => void;
  onOver: (error: unknown) => void;
}) {
  const [problem, setProblem] = useState("");
  const [busy, setBusy] = useState(false);
  const id = useId();

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const name = String(new FormData(form).get("name")).trim();
    if (!name) return setProblem("给小组起个名字。");
    setBusy(true);
    setProblem("");
    try {
      const made = await api.createGroup(name);
      form.reset();
      onMade(made.id);
    } catch (error) {
      if (isOver(error)) return onOver(error);
      setProblem(explain(error, "没有建成"));
    }
    setBusy(false);
  }

  return (
    <form onSubmit={submit} className="part">
      <h3>
        <label htmlFor={id}>{another ? "再建一个小组" : "建一个小组"}</label>
      </h3>
      <div className="row one-line">
        <input id={id} name="name" placeholder="小组的名字" maxLength={100} required />
        <button type="submit" disabled={busy}>
          建小组
        </button>
      </div>
      {problem && (
        <p role="alert" className="bad">
          {problem}
        </p>
      )}
    </form>
  );
}

type Asking =
  | { kind: "remove"; member: Member }
  | { kind: "owner"; member: Member }
  | { kind: "leave" }
  | { kind: "dissolve" };

const QUESTIONS: Record<Asking["kind"], { title: string; action: string; text: string }> = {
  remove: {
    title: "请这个人离开？",
    action: "请离开",
    text: "对方马上就看不到小组的资料了，传过的文件留在小组里。还能用的邀请链接会一起作废，免得对方用旧链接再进来。",
  },
  owner: {
    title: "交给这个人当组长？",
    action: "交出去",
    text: "以后由对方请人、请人离开和解散小组。你变成普通成员，自己拿不回来。你发出去的邀请链接会失效。",
  },
  leave: {
    title: "退出这个小组？",
    action: "退出小组",
    text: "你马上就看不到小组的资料了，传过的文件留在小组里。想再回来，要组长再请你。",
  },
  dissolve: {
    title: "解散这个小组？",
    action: "解散",
    text: "小组里的所有文件会一起删掉，包括别人传的，不能恢复。",
  },
};

function OneGroup({
  space,
  me,
  onSpaces,
  onLeft,
  onOver,
}: {
  space: Space;
  me: Me;
  onSpaces: () => void;
  /** One is not in the group any more, by one's own wish. */
  onLeft: () => void;
  onOver: (error: unknown) => void;
}) {
  const [members, setMembers] = useState<Member[] | null>(null);
  const [invitations, setInvitations] = useState<Invitation[]>([]);
  const [asking, setAsking] = useState<Asking | null>(null);
  const [problem, setProblem] = useState("");
  const [made, setMade] = useState<Made | null>(null);

  const read = useCallback(async () => {
    const found = await api.members(space.id);
    const owner = found.some((one) => one.user_id === me.id && one.role === "owner");
    setInvitations(owner ? await api.invitations(space.id) : []);
    setMembers(found);
  }, [space.id, me.id]);

  /** Does it, then reads everything again, whether it worked or not. */
  const run = useCallback(
    async (otherwise: string, action?: () => Promise<unknown>) => {
      setProblem("");
      let said = "";
      for (const [step, words] of [
        [action, otherwise],
        [read, "没有读到小组的情况"],
      ] as const) {
        try {
          await step?.();
        } catch (error) {
          if (isOver(error)) return onOver(error);
          said ||= explain(error, words);
        }
      }
      setProblem(said);
    },
    [read, onOver],
  );

  useEffect(() => {
    // Who is in the group is asked for when the dialog opens.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void run("");
  }, [run]);

  async function end(otherwise: string, action: () => Promise<unknown>) {
    try {
      await action();
    } catch (error) {
      if (isOver(error)) return onOver(error);
      return setProblem(explain(error, otherwise));
    }
    onLeft();
  }

  function yes(asked: Asking) {
    setAsking(null);
    if (asked.kind === "leave") return end("没有退出", () => api.removeMember(space.id, me.id));
    if (asked.kind === "dissolve") return end("没有解散", () => api.dissolve(space.id));
    setMade(null); // either of the two ends the links
    const id = asked.member.user_id;
    if (asked.kind === "remove") {
      return run("对方还在小组里", () => api.removeMember(space.id, id));
    }
    return run("没有交出去", async () => {
      await api.changeOwner(space.id, id);
      onSpaces();
    });
  }

  const alert = problem && (
    <p role="alert" className="bad">
      {problem}
    </p>
  );
  if (members === null) {
    return (
      alert || (
        <p role="status" className="soft">
          正在读…
        </p>
      )
    );
  }
  const owner = members.some((one) => one.user_id === me.id && one.role === "owner");
  return (
    <>
      {alert}
      <section className="part" aria-label="成员">
        <h3>成员，{members.length} 人</h3>
        <ul className="list">
          {members.map((member) => (
            <li key={member.user_id}>
              <Plain text={member.email} className="name" />
              <div className="row between">
                <span className="soft small">
                  {member.role === "owner" ? "组长" : "成员"}
                  {member.user_id === me.id && "，你自己"}
                </span>
                {owner && member.user_id !== me.id && (
                  <span className="row">
                    <button
                      type="button"
                      className="quiet"
                      onClick={() => setAsking({ kind: "owner", member })}
                    >
                      交给对方当组长<span className="hide">：{member.email}</span>
                    </button>
                    <button
                      type="button"
                      className="quiet"
                      onClick={() => setAsking({ kind: "remove", member })}
                    >
                      请离开<span className="hide">：{member.email}</span>
                    </button>
                  </span>
                )}
              </div>
            </li>
          ))}
        </ul>
        {!owner && (
          <button type="button" onClick={() => setAsking({ kind: "leave" })}>
            退出这个小组
          </button>
        )}
      </section>

      {owner && (
        <>
          <Invitations
            invitations={invitations}
            made={made}
            strangers={me.is_admin}
            onMake={(days, uses) =>
              run("没有生成", async () => setMade(await api.invite(space.id, days, uses)))
            }
            onRevoke={(id) => {
              if (made?.id === id) setMade(null);
              void run("没有作废", () => api.revoke(space.id, id));
            }}
          />
          <section className="part" aria-label="解散">
            <button type="button" onClick={() => setAsking({ kind: "dissolve" })}>
              解散这个小组
            </button>
            <p className="soft small">组长不能直接退出：先交给别人当组长，或者解散。</p>
          </section>
        </>
      )}

      {asking && (
        <Confirm
          title={QUESTIONS[asking.kind].title}
          action={QUESTIONS[asking.kind].action}
          no="先不"
          onYes={() => void yes(asking)}
          onNo={() => setAsking(null)}
        >
          {"member" in asking && (
            <p>
              <Plain text={asking.member.email} className="name" />
            </p>
          )}
          <p>{QUESTIONS[asking.kind].text}</p>
        </Confirm>
      )}
    </>
  );
}

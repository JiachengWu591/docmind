/**
 * What is on the page, made by the real components without a browser.
 *
 * Above all: nothing that stands in an answer, a document, a file name or a question ever becomes
 * a part of the page. It is text (DECISIONS D-032). That a browser would refuse to load anything
 * from outside even then is in lib/policy.test.ts.
 */
import { readFileSync } from "node:fs";

import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import type { Answer, Citation, Doc, Invitation } from "@/lib/types";

import { About } from "./About";
import { Ask } from "./Ask";
import { feedbackOf } from "./Feedback";
import { Files, statusText } from "./Files";
import { Invitations } from "./Invitations";
import { Login } from "./Login";
import { Plain } from "./Plain";
import { Prose } from "./Prose";
import { FIRST, Sources } from "./Sources";
import { Turn, Writing, type Asked } from "./Turn";

const nothing = () => {};

const NASTY = [
  '<img src="https://evil.example/?q=1" onerror="alert(1)">',
  "<script>alert(1)</script>",
  "![图](https://evil.example/x.png)",
  "[点这里](javascript:alert(1))",
  "https://evil.example/login",
  '"><iframe src=//evil.example></iframe>',
  "</span></div><style>*{display:none}</style>",
  "<a href='https://evil.example'>重新登录</a>",
  "&lt;b&gt; &amp;",
  "\u202Egnp.exe",
].join("\n");

/** The only elements the pages are made of. None of them can load anything. */
const OURS = new Set(
  ("article aside br button details div fieldset form h1 h2 h3 input label legend li main ol option p " +
    "progress section select span strong summary textarea ul").split(" "),
);

/** The one link that is on these pages, always the same: to what stands in docs/PRIVACY.md. */
const ABOUT = renderToStaticMarkup(<About />);

function check(page: string) {
  const html = page.replace(ABOUT, "");
  const tags = [...html.matchAll(/<\/?([a-z][a-z0-9]*)/gi)].map((match) => match[1].toLowerCase());
  expect(tags.length).toBeGreaterThan(0);
  expect(tags.filter((tag) => !OURS.has(tag))).toEqual([]);
  const attributes = [...html.matchAll(/<[a-z][^>]*>/gi)].join(" ").replace(/"[^"]*"/g, '""');
  expect(attributes).not.toMatch(/\s(src|href|srcset|style|action|formaction|on\w+)=/i);
}

const citation = (change: Partial<Citation> = {}): Citation => ({
  chunk_id: "c1",
  document_id: "d1",
  filename: "茶叶.pdf",
  page: 7,
  regions: [
    { page: 7, x0: 0, y0: 0, x1: 1, y1: 1 },
    { page: 8, x0: 0, y0: 0, x1: 1, y1: 1 },
  ],
  kind: "text",
  heading: "二 采摘",
  text: "春天采。",
  ai_description: null,
  ...change,
});

const answer = (change: Partial<Answer> = {}): Answer => ({
  answer_id: "a1",
  answered: true,
  answer: "春天。",
  citations: [citation()],
  which_document: false,
  whole_document: null,
  ai_description_cited: false,
  questions_left: 99,
  ...change,
});

const doc = (change: Partial<Doc> = {}): Doc => ({
  id: "d1",
  filename: "茶叶.pdf",
  kind: "pdf",
  size_bytes: 2048,
  created_at: "2026-12-18T00:00:00Z",
  status: "done",
  failure: null,
  finished_at: null,
  pages: 12,
  pages_with_problems: 0,
  can_delete: true,
  ...change,
});

function turn(asked: Partial<Asked>, documents: Doc[] = [doc()]) {
  return renderToStaticMarkup(
    <Turn
      asked={{ id: 1, question: "什么时候采？", startedAt: 0, unfinished: [], ...asked }}
      space="s"
      documents={documents}
      now={3000}
      onOpen={nothing}
      onAgain={nothing}
      onRetry={nothing}
      onOver={nothing}
    />,
  );
}

const files = (documents: Doc[] | null) =>
  renderToStaticMarkup(
    <Files
      space="s"
      documents={documents}
      maxMb={100}
      onChange={nothing}
      onOpen={nothing}
      onSummarize={nothing}
      onOver={nothing}
    />,
  );

describe("words of somebody else are only letters", () => {
  it("in an answer, its sources, a file name, a description and a question", () => {
    const html = turn({
      question: NASTY,
      unfinished: [NASTY],
      answer: answer({
        answer: NASTY,
        ai_description_cited: true,
        whole_document: { document_id: "d1", filename: NASTY, passages_read: 1, passages: 2 },
        citations: [
          citation({ filename: NASTY, heading: NASTY, text: NASTY, ai_description: NASTY }),
        ],
      }),
    });
    check(html);
    // And it is all there to be read, as it was written.
    expect(html).toContain("&lt;script&gt;alert(1)&lt;/script&gt;");
    expect(html).toContain("![图](https://evil.example/x.png)");
    expect(html).toContain("&amp;lt;b&amp;gt;");
  });

  it("in the list of files, and in the question which file is meant", () => {
    const nasty = [
      doc({ filename: NASTY }),
      doc({ id: "d2", filename: NASTY, status: "failed", failure: NASTY }),
    ];
    check(files(nasty));
    check(turn({ answer: answer({ which_document: true, answered: false }) }, nasty));
    check(renderToStaticMarkup(<Login note={NASTY} onLogin={nothing} />));
  });

  it("and the check above would notice if it were not so", () => {
    const html = `<p>${NASTY}</p>`;
    expect(() => check(html)).toThrow();
    expect(() => check('<p style="x">')).toThrow();
    check(renderToStaticMarkup(<Plain text={NASTY} />));
  });
});

describe("what is said about privacy", () => {
  const text = readFileSync("../docs/PRIVACY.md", "utf8");
  const html = renderToStaticMarkup(<Prose text={text} />);

  it("can be found before logging in, and next to the files", () => {
    expect(ABOUT).toContain('href="/privacy"');
    // Not in the same tab: questions and answers would be gone from the page.
    expect(ABOUT).toContain('target="_blank"');
    expect(renderToStaticMarkup(<Login note="" onLogin={nothing} />)).toContain(ABOUT);
    expect(files([doc()])).toContain(ABOUT);
  });

  it("is the whole text of the file, with no sign of Markdown left over", () => {
    const words = html.replace(/<[^>]+>/g, "");
    expect(words).not.toMatch(/\*\*|`|\]\(|^#|\|/m);
    const plain = text.replace(/\]\([^)]*\)|^\|[-|]+\|$|^- |^#+ |[*`|[\]\s]/gm, "");
    const shown = words.replace(/&quot;/g, '"').replace(/&amp;/g, "&").replace(/\s/g, "");
    expect(shown).toBe(plain);
    expect(html.match(/<table>/g)?.length).toBeGreaterThan(2);
  });

  it("only leads to pages that are meant", () => {
    const links = [...html.matchAll(/href="([^"]*)"/g)].map((match) => new URL(match[1]).host);
    expect(new Set(links)).toEqual(
      new Set(["cdn.deepseek.com", "api-docs.deepseek.com", "github.com"]),
    );
  });
});

describe("an answer", () => {
  it("names the file and the pages of its source", () => {
    const html = turn({ answer: answer() });
    expect(html).toContain("茶叶.pdf");
    expect(html).toContain("第 7–8 页");
    expect(html).toContain("春天采。");
  });

  it("is said to be on its way, and after a while that nothing is stuck", () => {
    expect(turn({})).toContain("正在找资料、写回答…");
    expect(renderToStaticMarkup(<Writing seconds={3} />)).not.toContain("没有卡住");
    expect(renderToStaticMarkup(<Writing seconds={9} />)).toContain("没有卡住");
  });

  it("says which document was summarized, and how much of it was read", () => {
    const whole = { document_id: "d1", filename: "茶叶.pdf", passages_read: 12, passages: 12 };
    const all = turn({ answer: answer({ whole_document: whole }) });
    expect(all).toContain("概括的是");
    expect(all).toContain("全文 12 段都看了");
    const part = turn({ answer: answer({ whole_document: { ...whole, passages: 90 } }) });
    expect(part).toContain("一共 90 段，只看了均匀挑出的 12 段");
  });

  it("asks back which file is meant, and does not say that there is nothing", () => {
    const said = "没有看出你问的是哪一份文件。请写上文件名，再问一次。";
    const asked = answer({ which_document: true, answered: false, citations: [], answer: said });
    const more = [doc(), doc({ id: "d2", filename: "咖啡.pdf" }), doc({ id: "d3", status: "queued", filename: "新的.pdf" })];
    const html = turn({ answer: asked }, more);
    expect(html).toContain("你问的是哪一份文件？");
    expect(html).toMatch(/<button[^>]*><span[^>]*>咖啡\.pdf/);
    expect(html).not.toContain("新的.pdf");
    expect(html).not.toContain("资料里没有");
    expect(html).not.toContain("有用");
  });

  it("says what was not ready when it was asked", () => {
    const html = turn({ unfinished: ["a.pdf", "b.pdf", "c.pdf", "d.pdf"], answer: answer() });
    expect(html).toContain("还有 4 份文件没处理完");
    expect(html).toContain("a.pdf、b.pdf、c.pdf");
    expect(turn({ answer: answer() })).not.toContain("没处理完");
  });

  it("marks what a model wrote about a picture", () => {
    const described = citation({ kind: "figure", text: "", ai_description: "一条下降的曲线。" });
    const html = turn({ answer: answer({ citations: [described], ai_description_cited: true }) });
    expect(html).toContain("AI 看图写的描述，不是原文");
    expect(html).toContain("它可能看错");
    expect(turn({ answer: answer() })).not.toContain("AI 看图");
  });

  it("does not show forty sources at once", () => {
    const many = Array.from({ length: 40 }, (_, n) => citation({ chunk_id: `c${n}` }));
    const html = renderToStaticMarkup(<Sources citations={many} documents={[]} onOpen={nothing} />);
    expect(html.match(/打开原文/g)).toHaveLength(FIRST);
    expect(html).toContain(`再看 ${40 - FIRST} 处出处`);
  });

  it("can be asked for again after a problem, which is said aloud", () => {
    const html = turn({ problem: "额度用完了" });
    expect(html).toContain('role="alert"');
    expect(html).toContain("再问一次");
  });
});

describe("the files", () => {
  it("says where each one is", () => {
    const now = Date.parse("2026-12-18T00:01:20Z");
    const waiting = doc({ status: "queued" });
    expect(statusText(waiting, now)).toBe("排队等处理，已等 1 分 20 秒");
    const earlier = { created_at: "2026-12-17T23:00:00Z" };
    const all = [waiting, doc({ ...earlier, status: "processing" }), doc(earlier)];
    expect(statusText(waiting, now, all)).toBe("排队等处理，已等 1 分 20 秒，前面还有 1 份");
    expect(statusText(doc({ status: "processing" }), now)).toBe("正在处理，已过 1 分 20 秒");
    expect(statusText(doc(), now)).toBe("12 页 · 2 KB");
    expect(statusText(doc({ kind: "pptx" }), now)).toBe("12 张幻灯片 · 2 KB");
    expect(statusText(doc({ status: "failed", failure: "encrypted" }), now)).toContain("密码");
  });

  it("says which pages may not be complete, and only offers what can be done", () => {
    expect(files([doc({ pages_with_problems: 2 })])).toContain("2 页可能不完整");
    const waiting = files([doc({ status: "processing", can_delete: false })]);
    for (const button of ["总结<", "打开<", "删除<"]) expect(waiting).not.toContain(button);
    expect(files([])).toContain("这里还没有文件");
    expect(files(null)).toContain("正在读文件列表");
  });

  it("gives every button a name that tells the files apart", () => {
    expect(files([doc()])).toMatch(/删除<span class="hide">《茶叶\.pdf》/);
  });
});

describe("the links into a group", () => {
  const invitation = (change: Partial<Invitation> = {}): Invitation => ({
    id: "i1",
    created_at: "2026-12-18T04:00:00Z",
    expires_at: "2026-12-25T04:00:00Z",
    uses: 2,
    max_uses: 5,
    state: "open",
    for_new_accounts: true,
    ...change,
  });
  const links = (invitations: Invitation[], strangers = true, link = "") =>
    renderToStaticMarkup(
      <Invitations
        invitations={invitations}
        made={link ? { id: "i1", link } : null}
        strangers={strangers}
        onMake={async () => {}}
        onRevoke={nothing}
      />,
    );

  it("say how often they were used, until when they work, and what became of them", () => {
    const open = links([invitation()]);
    expect(open).toContain("用过 2 次，最多 5 次");
    expect(open).toMatch(/12月2[456]日 \d\d:\d\d 过期/);
    expect(open).toContain(">能用<");
    expect(open).toContain(">作废<");
    const said = (["open", "used_up", "expired", "stopped"] as const).map((state) =>
      links([invitation({ state })]),
    );
    expect(new Set(said).size).toBe(4);
    for (const ended of said.slice(1)) expect(ended).not.toContain(">作废<");
  });

  it("say who can use them, and that a new one is shown once", () => {
    expect(links([])).toContain("没有账号的人可以用它注册");
    expect(links([], false)).toContain("只能请已经有账号的人");
    const made = links([invitation()], true, "https://docs.example.org/invite#token=abc");
    expect(made).toContain('value="https://docs.example.org/invite#token=abc"');
    expect(made).toContain("只显示这一次");
    expect(links([invitation()])).not.toContain("只显示这一次");
    check(made);
  });
});

describe("the questions of a day", () => {
  const ask = (left: number) =>
    renderToStaticMarkup(
      <Ask
        space="s"
        documents={[doc()]}
        turns={[]}
        open={null}
        left={left}
        onAsk={nothing}
        onOpen={nothing}
        onOver={nothing}
      />,
    );

  it("are only counted aloud near the end", () => {
    expect(ask(11)).not.toContain("今天");
    expect(ask(10)).toContain("今天还能问 10 次");
    expect(ask(0)).toContain("今天的提问次数用完了，北京时间 0 点重新算");
  });
});

describe("feedback", () => {
  it("only sends the question if the box is ticked", () => {
    expect(feedbackOf(false, "wrong", false, "私人的问题")).toEqual({
      useful: false,
      reason: "wrong",
      share_question: false,
      question: null,
    });
    expect(feedbackOf(false, null, true, "私人的问题").question).toBe("私人的问题");
    expect(feedbackOf(true, "wrong", false, "x").reason).toBeNull();
  });

  it("starts without permission", () => {
    expect(turn({ answer: answer() })).not.toContain("checked");
  });
});

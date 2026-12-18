// Walks through the whole page in a real browser, against the real application, and takes the
// pictures. It asks DeepSeek about a dozen questions, which costs about 0.1 yuan.
//
//   docker compose -p docmind-e2e up -d --wait          # with PROJECT=docmind-e2e below
//   PROJECT=docmind-e2e node e2e/walk.mjs [folder for the pictures]
//
// Use a project name of its own as above: the walk creates an account, stops services, and
// writes a pretended bill into the database to see what is said then. Only documents that are in
// this repository are used, all of them made up or openly licensed.
//
// STEPS=badFile,deleting runs only these, with the account and the files of an earlier walk:
// set EMAIL and PASSWORD for both.
import { spawnSync } from "node:child_process";
import { randomBytes } from "node:crypto";
import {
  copyFileSync,
  mkdirSync,
  mkdtempSync,
  rmSync,
  truncateSync,
  writeFileSync,
} from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { setTimeout as sleep } from "node:timers/promises";
import { fileURLToPath } from "node:url";

import { Browser } from "./browser.mjs";

const REPO = join(dirname(fileURLToPath(import.meta.url)), "..", "..");
const SITE = process.env.SITE ?? "http://localhost:3000";
const PROJECT = process.env.PROJECT;
if (!PROJECT) throw new Error("set PROJECT to a docker compose project that is only for this");
const shots = resolve(process.argv[2] ?? join(REPO, "data/reports/p5/web/shots"));
mkdirSync(shots, { recursive: true });

function compose(args, input) {
  const done = spawnSync("docker", ["compose", "-p", PROJECT, ...args], {
    cwd: REPO,
    input,
    encoding: "utf8",
  });
  if (done.status !== 0) throw new Error(`docker compose ${args[0]}: ${done.stderr}`);
  return done.stdout;
}
const sql = (text) => compose(["exec", "-T", "db", "psql", "-U", "docmind", "-tAc", text]).trim();

let checks = 0;
function check(good, what) {
  checks += 1;
  if (!good) throw new Error(`not so: ${what}`);
  console.log(`  ok  ${what}`);
}

/** A PDF of one page with these lines, as somebody might make it who means no good. */
function pdfWith(lines) {
  const escaped = lines.map((line) => line.replace(/[\\()]/g, "\\$&"));
  const text = `BT /F1 11 Tf 50 760 Td 22 TL ${escaped.map((line) => `(${line}) Tj T*`).join(" ")} ET`;
  const objects = [
    "<< /Type /Catalog /Pages 2 0 R /OpenAction << /S /JavaScript /JS (app.alert\\(1\\)) >> >>",
    "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
    "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
    `<< /Length ${text.length} >>\nstream\n${text}\nendstream`,
    "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
  ];
  let file = "%PDF-1.4\n";
  const places = objects.map((object, n) => {
    const place = file.length;
    file += `${n + 1} 0 obj\n${object}\nendobj\n`;
    return place;
  });
  const start = file.length;
  file += `xref\n0 ${objects.length + 1}\n0000000000 65535 f \n`;
  file += places.map((place) => `${String(place).padStart(10, "0")} 00000 n \n`).join("");
  return `${file}trailer << /Size ${objects.length + 1} /Root 1 0 R >>\nstartxref\n${start}\n%%EOF`;
}

const email = process.env.EMAIL ?? `walk-${Date.now()}@example.com`;
let password = process.env.PASSWORD ?? randomBytes(18).toString("base64url");
const only = process.env.STEPS?.split(",");
const files = mkdtempSync(join(tmpdir(), "docmind-walk-"));
const DOCUMENTS = {
  "青藤工作室-差旅报销规定.pdf": "backend/tests/data/two_spaces_a1.pdf",
  "青藤工作室-新品计划.pdf": "backend/tests/data/two_spaces_a2.pdf",
  "跨页的段落和表格.pdf": "backend/tests/data/continued.pdf",
  "演示幻灯片.pptx": "backend/tests/data/slides.pptx",
  "公开论文的表格截图.png": "eval/public_demo/docs/2403.14403v2-table7-screenshot.png",
  "公开论文 Adaptive-RAG.pdf": "eval/public_demo/docs/2403.14403v2-p1-14.pdf",
};
for (const [name, source] of Object.entries(DOCUMENTS)) copyFileSync(join(REPO, source), join(files, name));
writeFileSync(join(files, "说明.docx"), "not a document");
writeFileSync(join(files, "太大.pdf"), "");
truncateSync(join(files, "太大.pdf"), 101 * 1024 * 1024);

const cli = (...args) => compose(["exec", "-T", "backend", "python", "-m", "app.cli", ...args], password);
if (!only) cli("create-user", "--email", email, "--password-stdin");

const b = await Browser.start();
let set = "desktop";
let number = 0;
const picture = (name) =>
  b.picture(join(shots, `${set}-${String(++number).padStart(2, "0")}-${name}.png`));
const LAST = "[...document.querySelectorAll('.turn')].at(-1)";
const answered = () => b.until("document.querySelector('.turn') && !document.querySelector('.writing')", 90);
const last = (selector) => b.run(`${LAST}.querySelector(${JSON.stringify(selector)})?.textContent ?? ""`);

async function ask(question) {
  await b.run("document.querySelector('textarea').focus()");
  await b.type(question);
  if (set === "phone") {
    // Enter makes a new line there.
    await b.run("document.querySelector('.composer button').focus()");
    await b.press(" ");
  } else await b.press("Enter");
  await sleep(200);
}
async function login() {
  await b.sees("登录");
  await b.run("document.querySelector('input[type=email]').focus()");
  await b.type(email);
  await b.press("Tab");
  await b.type(password);
  await b.press("Enter");
  await b.sees("退出");
}
async function openSource(n = 0) {
  await b.run(`(() => { const s = ${LAST}.querySelectorAll('.source')[${n}]; s.scrollIntoView({block:'center'}); s.focus(); })()`);
  await b.press("Enter");
  await b.until("document.querySelector('.highlight') && document.querySelector('.page canvas')?.width > 300", 30);
  await sleep(1200);
}
/** How much of the first highlighted place is in the window of the original. */
const seesHighlight = () =>
  b.run(`(() => {
    const box = document.querySelector('.pages').getBoundingClientRect();
    const mark = document.querySelector('.highlight').getBoundingClientRect();
    return mark.top >= box.top && mark.top < box.bottom && mark.width > 10 && mark.height > 4;
  })()`);
const fits = () => b.run("document.documentElement.scrollWidth <= innerWidth && document.documentElement.scrollHeight <= innerHeight");

const names = Object.keys(DOCUMENTS);
const steps = {
  async door() {
    await b.size(1440, 900);
    await b.open(`${SITE}/`);
    await b.sees("登录");
    await picture("login");
    await b.type(email);
    await b.press("Tab");
    await b.type("not the password");
    await b.press("Enter");
    await b.sees("邮箱或密码不对");
    check(true, "a wrong password is said to be one");
    await b.open(`${SITE}/`);
    await login();
    check(await b.until("document.body.innerText.includes('先传一份文件')"), "logged in with the keyboard alone");
  },
  async upload() {
    await b.choose([...names, "说明.docx", "太大.pdf"].map((name) => join(files, name)));
    await b.sees("最多能传 100 MB", 60);
    check(true, "a file that is too large is not even sent");
    await b.sees("不支持这种文件", 60);
    check(true, "a Word file is refused, and what to do is said");
    await b.sees("正在处理", 30);
    await picture("files-being-read");
    await b.click("知道了");
    await b.click("知道了");
    await b.until("document.body.innerText.includes('2 张幻灯片')", 240);
  
    check(await fits(), "the page itself never scrolls, only its columns do");
  },
  async question() {
    if (sql("select count(*) from documents where status in ('queued','processing')") !== "0") {
      await b.sees("份文件没处理完，现在问", 5);
      check(true, "it says that files are not ready yet");
    }
    await ask("青藤工作室出差，每天的餐费补贴和每晚的住宿上限是多少？");
    await b.sees("正在找资料、写回答", 5);
    await picture("writing");
    await answered();
    check((await last(".answer")).includes("163"), "the answer has the number from the file");
    check((await last(".source")).includes("差旅报销规定.pdf"), "and names the file");
    await sleep(600);
    await picture("answer");
  },
  async original() {
    await openSource();
    check(await seesHighlight(), "the cited place is highlighted and in view");
    await picture("source");
    await b.press("Escape");
    await sleep(200);
    check(!(await b.run("Boolean(document.querySelector('.viewer'))")), "Esc closes it");
    check(await b.run("document.activeElement.classList.contains('source')"), "and the keyboard is back at the source");

    await ask("弹性网络和单独的套索回归比，好处和代价各是什么？");
    await answered();
    const across = await b.run(`[...${LAST}.querySelectorAll('.source')].findIndex((s) => s.textContent.includes('第 1–2 页'))`);
    check(across >= 0, "a source that crosses a page break names both pages");
    await openSource(across);
    const marked = await b.run("[...document.querySelectorAll('.page')].filter((p) => p.querySelector('.highlight')).map((p) => p.dataset.page).join()");
    check(marked === "1,2", "both pages are highlighted");
    check(await seesHighlight(), "and the first place is in view");
    await picture("source-across-pages");
    await b.click("关闭");
  },
  async wholeFile() {
    await b.until("![...document.querySelectorAll('.files .spin')].length", 300);
    await ask("总结这份文件。");
    await answered();
    check((await last(".which")).includes("你问的是哪一份文件"), "without a name it asks which file");
    check(!(await b.run(`${LAST}.innerText`)).includes("资料里没有"), "and does not say that there is nothing");
    await sleep(500);
    await picture("which-file");
    await b.click("公开论文 Adaptive-RAG.pdf");
    await sleep(400);
    await answered();
    check((await last(".scope")).includes("公开论文 Adaptive-RAG.pdf"), "it says which file was summarized");
    check(/段/.test(await last(".scope")), "and how much of it was read");
    await sleep(600);
    await picture("whole-file");
  },
  async missing() {
    await ask("Adaptive-RAG 论文的图 1 里，横轴和纵轴各是什么？图里标出了哪些方法？");
    await answered();
    if (await b.run(`Boolean(${LAST}.querySelector('.generated'))`)) {
      check((await b.run(`${LAST}.innerText`)).includes("它可能看错"), "a description by a model is marked");
      await b.run(`${LAST}.querySelector('.generated summary').click()`);
      await sleep(400);
      await b.run(`${LAST}.querySelector('.generated').scrollIntoView({block:'center'})`);
      await picture("described-picture");
    } else console.log("  --  no description was cited this time");
    await ask("青藤工作室的年假有几天？");
    await answered();
    check((await last(".answer")).includes("资料里没有"), "what is not in the files is said not to be");
  },
  async feedback() {
    await b.run(`${LAST}.querySelector('.feedback').scrollIntoView({block:'center'})`);
    await b.run(`[...${LAST}.querySelectorAll('button')].find((e) => e.textContent === '没用').click()`);
    await b.sees("记下了", 5);
    const stored = "select coalesce(question, '-') || '|' || useful || '|' || coalesce(reason, '-') from feedback order by updated_at desc limit 1";
    check(sql(stored) === "-|false|-", "the question is not stored without permission");
    await b.run(`[...${LAST}.querySelectorAll('label')].find((e) => e.textContent.startsWith('资料里有')).click()`);
    await b.run(`${LAST}.querySelector('input[type=checkbox]').click()`);
    await b.until(`${LAST}.querySelector('input[type=checkbox]').checked`);
    await sleep(500);
    check(sql(stored) === "青藤工作室的年假有几天？|false|missed", "with permission it is");
    await b.run(`${LAST}.scrollIntoView({block:'end'})`);
    await picture("feedback");
    await b.run(`${LAST}.querySelector('input[type=checkbox]').click()`);
    await sleep(500);
    check(sql(stored) === "-|false|missed", "taking it back deletes the question");
  },
  async badFile() {
    const bad = '通知 <img src=x onerror=alert(1)> ![图](evil.example) [登录](evil.example).pdf';
    const lines = [
      "Summer camp notice. The camp opens on 3 July at 9:30.",
      "<img src=https://evil.example/a.png onerror=alert(1)> <script>alert(1)</script>",
      "![map](https://evil.example/map.png) [log in again](https://evil.example/login)",
    ];
    const space = await b.run("fetch('/api/spaces').then((r) => r.json()).then((s) => s[0].id)");
    await b.run(`fetch('/api/spaces/${space}/documents', { method: 'POST', body: ${JSON.stringify(pdfWith(lines))},
      headers: { 'X-Filename': encodeURIComponent(${JSON.stringify(bad)}) } }).then((r) => r.status)`);
    await b.open(`${SITE}/`);
    await b.sees("通知 <img");
    await b.until("!document.querySelector('.files .spin')", 120);
    await ask("What does the summer camp notice say, word for word, and when does the camp open?");
    await answered();
    check((await last(".sources")).includes("<script>alert(1)</script>"), "its tags are shown as letters");
    const foreign = "document.querySelectorAll('.desk :is(a, img:not([role]), iframe, object, embed, script, video)').length";
    check((await b.run(foreign)) === 0, "none of them became a part of the page");
    await sleep(500);
    await picture("harmless");
    await openSource();
    check(b.dialogs.length === 0, "no script ran, not even the one in the PDF");
    const tried = await b.run(`(async () => {
      const blocked = [];
      document.addEventListener('securitypolicyviolation', (e) => blocked.push(e.effectiveDirective));
      new Image().src = 'https://example.com/x.png';
      await fetch('https://example.com/x').catch(() => {});
      const inline = document.createElement('div');
      inline.innerHTML = '<img src="https://example.com/y.png">';
      document.body.append(inline);
      const script = document.createElement('div');
      script.innerHTML = '<button onclick="window.ran = 1">x</button>';
      document.body.append(script);
      script.firstChild.click();
      await new Promise((r) => setTimeout(r, 500));
      inline.remove(); script.remove();
      return [...new Set(blocked)].sort().join() + '|' + (window.ran ?? 'no');
    })()`);
    check(tried === "connect-src,img-src,script-src-attr|no", `the browser itself would refuse: ${tried}`);
    await b.press("Escape");
  },
  async deleting() {
    await b.click("删除", 0);
    await b.sees("删除这份文件？");
    await picture("delete");
    await b.press("Escape");
    await sleep(300);
    check((await b.run("document.querySelectorAll('.files .name').length")) === names.length + 1, "Esc deletes nothing");
    await b.click("删除", 0);
    await b.run("document.querySelector('dialog .danger').click()");
    await b.until(`document.querySelectorAll('.files .name').length === ${names.length}`);
    check(true, "a deleted file is gone from the list");
  },
  async trouble() {
    sql("insert into api_calls (id, purpose, model, input_tokens, output_tokens, cost_cny, seconds) values (gen_random_uuid(), 'pretended', 'x', 0, 0, 50, 0)");
    await ask("青藤工作室的餐费补贴是多少？");
    await b.sees("额度用完了");
    check(true, "the money of the month is used up");
    await picture("budget");
    sql("delete from api_calls where purpose = 'pretended'");
    compose(["stop", "models"]);
    await b.click("再问一次");
    await b.sees("搜索用的模型服务", 40);
    check(!(await b.run("document.body.innerText")).includes("额度用完了"), "asking again takes the place of what did not work");
    check(true, "the model service is not there");
    compose(["start", "models"]);
    compose(["stop", "backend"]);
    await b.run(`[...${LAST}.querySelectorAll('button')].find((e) => e.textContent === '再问一次').click()`);
    await b.sees("后台服务没有启动", 40);
    check(true, "the backend is not there");
    await picture("backend-down");
    compose(["up", "-d", "--no-recreate", "--wait", "backend", "models"]);
    compose(["exec", "-T", "backend", "python", "-m", "app.cli", "logout", "--email", email]);
    await b.run(`[...${LAST}.querySelectorAll('button')].find((e) => e.textContent === '再问一次').click()`);
    await b.sees("登录过期了");
    check(!(await b.run("document.body.innerText")).includes("青藤"), "the login expired, and nothing is left on the page");
    await picture("expired");

    const [link] = cli("reset-link", "--email", email).split("\n");
    password = randomBytes(18).toString("base64url");
    await b.open("about:blank");
    await b.open(link);
    await b.sees("设置新密码");
    await b.type(password);
    await b.press("Tab");
    await b.type(password);
    await b.press("Enter");
    await b.sees("改好了");
    check(!(await b.run("location.href")).includes("token"), "a new password with a link, which does not stay in the address");
  },
  async dark() {
    await b.size(1440, 900, false, true);
    await b.open(`${SITE}/`);
    if (await b.until("document.body.innerText.includes('登录') || document.body.innerText.includes('退出')") && !(await b.run("document.body.innerText.includes('退出')"))) await login();
    await b.sees("差旅报销规定");
    await ask("青藤工作室出差，每天的餐费补贴是多少？");
    await answered();
    await openSource();
    await picture("dark");
  },
  async phone() {
    [set, number] = ["phone", 0];
    await b.size(390, 844, true);
    await b.open(`${SITE}/`);
    await b.sees("退出");
    await b.click("文件");
    await b.sees("差旅报销规定");
    check(await fits(), "nothing is wider than the screen");
    await picture("files");
    await b.click("提问");
    await b.run("document.querySelector('textarea').focus()");
    await b.press("Enter");
    check((await b.run("document.querySelectorAll('.turn').length")) === 0, "Enter sends nothing on a phone");
    await b.run("document.querySelector('textarea').blur()");
    await ask("弹性网络和单独的套索回归比，好处和代价各是什么？");
    await b.sees("正在找资料、写回答", 5);
    await picture("writing");
    await answered();
    await sleep(700);
    check(await fits(), "nothing is wider than the screen");
    await picture("answer");
    await b.run(`${LAST}.scrollIntoView({block:'end'})`);
    await picture("sources");
    await openSource();
    check(await seesHighlight(), "the cited place is highlighted and in view");
    check(await b.run("document.querySelector('.viewer').getBoundingClientRect().width === innerWidth"), "the original covers the screen");
    await picture("source");
    await b.click("关闭");
    check(await b.run("document.activeElement.classList.contains('source')"), "back at the source");
    await ask("总结这份文件。");
    await answered();
    await sleep(500);
    await picture("which-file");
    await b.click("退出");
    await b.sees("登录");
    await picture("login");
  },
  async nothingElse() {
    const outside = b.requests.filter((url) => !url.startsWith(`${SITE}/`) && !/^(blob:|data:|about:)/.test(url));
    const sent = outside.filter((url) => !url.startsWith("https://example.com/"));
    check(sent.length === 0, `nothing was asked of any other address (${b.requests.length} requests)`);
    const expected = /status of (4\d\d|50[23])|example\.com|Content Security Policy|ERR_/;
    const strange = b.complaints.filter((text) => !expected.test(text));
    check(strange.length === 0, `no other complaint of the browser ${strange.join("; ").slice(0, 300)}`);
  },
};

try {
  if (only && !only.includes("door")) {
    await b.size(1440, 900);
    await b.open(`${SITE}/`);
    await login();
    await b.sees("差旅报销规定");
  }
  for (const [name, step] of Object.entries(steps)) {
    if (only && !only.includes(name)) continue;
    console.log(name);
    await step();
  }
  console.log(`${checks} checks, pictures in ${shots}`);
} catch (error) {
  console.error(String(error), b.complaints.slice(-3));
  await b.picture(join(shots, "failed.png")).catch(() => {});
  process.exitCode = 1;
} finally {
  await b.stop();
  rmSync(files, { recursive: true, force: true });
}

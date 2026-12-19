// Takes the pictures of the README, docs/images/. Everything on them is made up, or openly
// licensed. Two questions to DeepSeek, less than 0.02 yuan.
//
//   docker compose -p docmind-e2e up -d --wait          # with PROJECT=docmind-e2e below
//   PROJECT=docmind-e2e node e2e/pictures.mjs ../docs/images
//
// Use a project name of its own, as for walk.mjs: this creates an account.
import { randomBytes } from "node:crypto";
import { copyFileSync, mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { setTimeout as sleep } from "node:timers/promises";

import { cli, picturesIn, REPO, SITE } from "./app.mjs";
import { Browser } from "./browser.mjs";

const shots = picturesIn("readme");
const files = mkdtempSync(join(tmpdir(), "docmind-pictures-"));
const DOCUMENTS = {
  "论文 Adaptive-RAG.pdf": "eval/public_demo/docs/2403.14403v2-p1-14.pdf",
  "论文里的表格，截图.png": "eval/public_demo/docs/2403.14403v2-table7-screenshot.png",
  "统计学习 第三章.pdf": "backend/tests/data/continued.pdf",
  "演示幻灯片.pptx": "backend/tests/data/slides.pptx",
  "青藤工作室-新品计划.pdf": "backend/tests/data/two_spaces_a2.pdf",
  "青藤工作室-差旅报销规定.pdf": "backend/tests/data/two_spaces_a1.pdf",
};
for (const [name, source] of Object.entries(DOCUMENTS)) copyFileSync(join(REPO, source), join(files, name));

const email = process.env.EMAIL ?? `lin${Date.now() % 1000}@example.com`;
const password = randomBytes(18).toString("base64url");
cli(["create-user", "--admin", "--email", email, "--password-stdin"], password);

const b = await Browser.start();
const LAST = "[...document.querySelectorAll('.turn')].at(-1)";
async function ask(question) {
  await b.run("document.querySelector('textarea').focus()");
  await b.type(question);
  await b.run("document.querySelector('.composer button').focus()");
  await b.press(" ");
  await sleep(300);
  await b.until("document.querySelector('.turn') && !document.querySelector('.writing')", 90);
  await sleep(700);
}
async function openSource() {
  await b.run(`${LAST}.querySelector('.source').click()`);
  await b.until("document.querySelector('.highlight') && document.querySelector('.page canvas')?.width > 300", 30);
  await sleep(1500);
}
const picture = async (name) => {
  // No cursor and no frame around what was clicked last.
  await b.run("document.activeElement?.blur()");
  await b.picture(join(shots, name));
};

try {
  await b.size(1360, 800);
  await b.open(`${SITE}/`);
  await b.until("document.activeElement?.type === 'email'");
  await b.type(email);
  await b.press("Tab");
  await b.type(password);
  await b.press("Enter");
  await b.sees("先传一份文件");
  await b.choose(Object.keys(DOCUMENTS).map((name) => join(files, name)));
  await b.until(
    `document.querySelectorAll('[aria-label="文件列表"] .name').length === ${Object.keys(DOCUMENTS).length} && !document.querySelector('.files .spin, progress')`,
    600,
  );
  await ask("出差一天餐费补多少？住宿最多报多少？");
  await openSource();
  await b.run("document.querySelector('.pages').scrollTo(0, 0)");
  await picture("answer.png");
  await b.press("Escape");

  await b.size(390, 780, true);
  await b.open(`${SITE}/`);
  await b.sees("退出");
  await ask("弹性网络和单独的套索回归比，好处和代价各是什么？");
  await b.run(`${LAST}.scrollIntoView({ block: "start" })`);
  await picture("phone.png");

  await b.size(1360, 800);
  await b.open(`${SITE}/`);
  await b.sees("退出");
  await b.click("小组");
  await b.run("document.querySelector('dialog input[name=name]').focus()");
  await b.type("读书小组");
  await b.press("Enter");
  await b.sees("成员，1 人");
  await b.sees("生成链接");
  await picture("group.png");
  console.log(`pictures in ${shots}`);
} finally {
  await b.stop();
  rmSync(files, { recursive: true, force: true });
}

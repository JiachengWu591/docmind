// Two people with a browser each, against the real application: one starts a group and sends a
// link, the other registers with it, sees the files of the group and nothing else, and sees
// nothing any more once asked to leave. Then the limits. Two questions to DeepSeek, less than 0.01 yuan.
//
//   docker compose -p docmind-e2e up -d --wait          # with PROJECT=docmind-e2e below
//   PROJECT=docmind-e2e node e2e/groups.mjs [folder for the pictures]
//
// Use a project name of its own, as for walk.mjs: this creates accounts, changes numbers in the
// database and restarts the backend.
import { randomBytes } from "node:crypto";
import { copyFileSync, mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { setTimeout as sleep } from "node:timers/promises";

import { check, checks, cli, compose, picturesIn, REPO, SITE, sql, strangeIn } from "./app.mjs";
import { Browser } from "./browser.mjs";

const shots = picturesIn("groups");
const files = mkdtempSync(join(tmpdir(), "docmind-groups-"));
const place = (name) => join(files, name);
const PRIVATE = "只给自己看的笔记.pdf";
const SHARED = ["青藤工作室-差旅报销规定.pdf", "青藤工作室-新品计划.pdf"];
for (const [name, source] of [
  [PRIVATE, "continued.pdf"],
  [SHARED[0], "two_spaces_a1.pdf"],
  [SHARED[1], "two_spaces_a2.pdf"],
]) {
  copyFileSync(join(REPO, "backend/tests/data", source), place(name));
}

const stamp = Date.now();
const password = () => randomBytes(18).toString("base64url");
const owner = { email: `owner-${stamp}@example.com`, password: password() };
const guest = { email: `guest-${stamp}@example.com`, password: password() };
cli(["create-user", "--admin", "--email", owner.email, "--password-stdin"], owner.password);

const [a, b] = [await Browser.start(), await Browser.start()];
let number = 0;
const picture = (browser, name) =>
  browser.picture(join(shots, `${String(++number).padStart(2, "0")}-${name}.png`));
const words = (browser) => browser.run("document.body.innerText");
const address = (browser) => browser.run("location.href");
const focus = (browser, selector) =>
  browser.run(`document.querySelector(${JSON.stringify(selector)}).focus()`);
/** The status of an answer to a request from inside the page, with its cookies. */
const status = (browser, path) => browser.run(`fetch('/api${path}').then((r) => r.status)`);
const chosenSpace = (browser) =>
  browser.run("document.querySelector('header select')?.selectedOptions[0].textContent ?? ''");

async function fillIn(browser, values) {
  for (const value of values) {
    await browser.run("document.activeElement.select?.()");
    await browser.type(value);
    await browser.press("Tab");
  }
  await browser.press("Enter");
}
async function login(browser, { email, password }) {
  await browser.until("document.activeElement?.type === 'email'");
  await browser.type(email);
  await browser.press("Tab");
  await browser.type(password);
  await browser.press("Enter");
}
async function upload(browser, names) {
  await browser.choose(names.map(place));
  await browser.until(
    `document.querySelectorAll('[aria-label="文件列表"] .name').length >= ${names.length} && !document.querySelector('.files .spin, progress')`,
    300,
  );
}
async function makeLink(uses) {
  if (!(await a.run("Boolean(document.querySelector('dialog'))"))) await a.click("小组");
  await a.until("Boolean(document.querySelector('select[name=uses]'))");
  const before = await a.run("document.querySelector('.made input')?.value ?? ''");
  await a.run(`document.querySelector('select[name=uses]').value = '${uses}'`);
  await a.click("生成链接");
  return a.until(
    `(() => { const v = document.querySelector('.made input')?.value; return v !== ${JSON.stringify(before)} && v; })()`,
  );
}
/** Yes to the question that is in front of everything. */
const confirm = (browser) =>
  browser.run("[...document.querySelectorAll('dialog')].at(-1).querySelector('.danger').click()");
/** Opens the dialog of the group anew, so that it shows what is so now. */
async function openGroup(browser) {
  if (await browser.run("Boolean(document.querySelector('dialog'))")) await browser.click("关闭");
  await browser.click("小组");
  await browser.sees("成员，");
}
async function ask(browser, question) {
  await focus(browser, "textarea");
  await browser.type(question);
  await browser.press("Enter");
  await sleep(200);
  await browser.until("document.querySelector('.turn') && !document.querySelector('.writing')", 90);
}

let link = "";
let group = "";
const secrets = [];
const steps = {
  async starting() {
    for (const browser of [a, b]) await browser.size(1280, 860);
    await a.open(`${SITE}/`);
    await login(a, owner);
    await a.sees("先传一份文件");
    await upload(a, [PRIVATE]);
    await a.click("小组");
    await a.sees("个人空间在网页上只有你自己能看");
    await focus(a, "dialog input[name=name]");
    await a.type("青藤工作室");
    await a.press("Enter");
    await a.sees("成员，1 人");
    check((await chosenSpace(a)) === "小组：青藤工作室", "a new group, and one is in it");
    check(!(await words(a)).includes(PRIVATE), "the files of the personal space are not shown in it");
    await a.press("Escape");
    await upload(a, SHARED);
    group = await a.run("document.querySelector('header select').value");
  },
  async inviting() {
    link = await makeLink(1);
    secrets.push(link.split("#token=")[1]);
    check(link.startsWith(`${SITE}/invite#token=`) && secrets[0].length >= 43, "a link with a long secret after #");
    await a.sees("用过 0 次，最多 1 次");
    await picture(a, "owner-new-link");
    await a.click("关闭");
    await a.click("小组");
    await a.sees("用过 0 次，最多 1 次");
    check(!(await a.run("Boolean(document.querySelector('.made'))")), "the link is shown once");
    await a.click("关闭");
  },
  async registering() {
    await b.open(link);
    await b.sees("我没有账号");
    check((await address(b)) === `${SITE}/invite`, "the secret is gone from the address");
    const kept = await b.run(
      "JSON.stringify([history.state, {...localStorage}, {...sessionStorage}, document.cookie, document.documentElement.outerHTML])",
    );
    check(!kept.includes(secrets[0]), "and is nowhere in the page or what the browser stores for it");
    await picture(b, "guest-invited");
    // Somebody who tries out whether an address has an account.
    await focus(b, "input[type=email]");
    await fillIn(b, [owner.email, guest.password, guest.password]);
    await b.sees("没有成功。可能是链接过期");
    check(true, "an address that has an account is not said to have one");
    await picture(b, "guest-refused");
    await focus(b, "input[type=email]");
    await fillIn(b, [guest.email, guest.password, guest.password]);
    await b.sees("差旅报销规定", 30);
    check((await chosenSpace(b)) === "小组：青藤工作室", "registered, logged in and in the group at once");
    check((await address(b)) === `${SITE}/`, "with nothing in the address");
    await picture(b, "guest-in-the-group");
  },
  async using() {
    await ask(b, "青藤工作室出差，每天的餐费补贴和每晚的住宿上限是多少？");
    check((await words(b)).includes("163"), "the guest gets an answer from the files of the group");
    check(!(await words(b)).includes("删除"), "and cannot delete what others brought");
    const personal = await a.run("fetch('/api/spaces').then((r) => r.json()).then((s) => s[0].id)");
    check((await status(b, `/spaces/${personal}/documents`)) === 404, "the personal space of the owner is not there for the guest");
    await b.click("小组");
    await b.sees("成员，2 人");
    const seen = await b.run("document.querySelector('dialog').innerText");
    check(!/请离开|生成链接|解散|交给对方/.test(seen), "a member is offered nothing that only the owner may do");
    check((await status(b, `/spaces/${group}/invitations`)) === 403, "and would be refused");
    await picture(b, "guest-members");
    await b.press("Escape");
    await b.run("document.querySelector('header select').selectedIndex = 0; document.querySelector('header select').dispatchEvent(new Event('change', {bubbles: true}))");
    await b.sees("先传一份文件");
    check(!(await words(b)).includes(PRIVATE), "the personal space of the guest is empty");
    await b.run(`(() => { const s = document.querySelector('header select'); s.value = '${group}'; s.dispatchEvent(new Event('change', {bubbles: true})); })()`);
    await b.sees("差旅报销规定");
  },
  async removing() {
    await b.click("打开", 0);
    await b.until("document.querySelector('.page canvas')?.width > 300", 30);
    check(await b.run("getComputedStyle(document.activeElement).outlineStyle") === "none", "no frame around the title that got the keyboard");
    const opened = await b.run("fetch('/api/spaces/' + document.querySelector('header select').value + '/documents').then((r) => r.json()).then((d) => d[0].id)");
    await picture(b, "guest-reading");
    link = await makeLink(5);
    secrets.push(link.split("#token=")[1]);
    await a.click("请离开");
    await a.sees("请这个人离开？");
    await picture(a, "owner-removing");
    await confirm(a);
    await a.sees("成员，1 人");
    const since = Date.now();
    check((await status(b, `/spaces/${group}/documents/${opened}/pdf`)) === 404, "the next request of the guest is refused");
    // Nobody touches the page of the guest.
    await b.until("!document.body.innerText.includes('青藤')", 15);
    console.log(`      what was on the page went away after ${((Date.now() - since) / 1000).toFixed(1)} s`);
    check(!(await b.run("Boolean(document.querySelector('.viewer, .turn'))")), "files, answers and the open document left the page by themselves");
    check((await words(b)).includes("你已经不在刚才那个小组里了"), "and it says why");
    await picture(b, "guest-removed");
    check(!(await a.run("Boolean(document.querySelector('[aria-label=\"发过的链接\"]'))")), "the links that were still open are gone too");
    await b.open("about:blank");
    await b.open(link);
    await b.click("用这个账号加入");
    await b.sees("没有成功");
    check(true, "an old link does not let the guest in again");
  },
  async again() {
    link = await makeLink(5);
    secrets.push(link.split("#token=")[1]);
    await b.open("about:blank");
    await b.open(link);
    await b.click("换一个账号");
    await b.click("我有账号");
    await login(b, guest);
    await b.sees("差旅报销规定", 30);
    check((await chosenSpace(b)) === "小组：青藤工作室", "with an account: log in, and one is in the group");
  },
  async handingOver() {
    await openGroup(a);
    await a.click("交给对方当组长");
    await confirm(a);
    await a.sees("退出这个小组");
    check(!/请离开|生成链接|解散/.test(await words(a)), "handed over: the old owner is a member now");
    await openGroup(b);
    await b.sees("只能请已经有账号的人");
    check((await words(b)).includes("解散这个小组"), "and the new one has everything an owner has");
    await b.click("生成链接");
    const other = (await b.until("document.querySelector('.made input')?.value")).split("#token=")[1];
    secrets.push(other);
    const refused = await a.run(`fetch('/api/auth/register', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ token: ${JSON.stringify(other)}, email: 'stranger-${stamp}@example.com', password: ${JSON.stringify(password())} }) }).then(async (r) => r.status + (await r.text()))`);
    check(refused === '404{"detail":"INVITATION_NOT_VALID"}', "whose link makes no new account, not being an administrator's");
    await b.click("交给对方当组长");
    await confirm(b);
    await b.sees("退出这个小组");
    await openGroup(a);
    check((await words(a)).includes("生成链接"), "and back again");
  },
  async leaving() {
    link = await makeLink(5);
    secrets.push(link.split("#token=")[1]);
    await b.click("退出这个小组");
    await b.sees("传过的文件留在小组里");
    await confirm(b);
    await b.sees("先传一份文件");
    check(!(await words(b)).includes("青藤"), "left by oneself, and it is gone");
    const rows = "document.querySelectorAll('[aria-label=\"发过的链接\"] li').length";
    const before = await a.run(rows);
    check((await words(a)).includes("停用了"), "the link of whoever is no longer the owner is shown as stopped");
    await a.click("作废"); // the newest comes first
    await a.until(`!document.querySelector('.made') && ${rows} === ${before - 1}`);
    await b.open("about:blank");
    await b.open(link);
    await b.click("用这个账号加入");
    await b.sees("没有成功");
    check(true, "a link that was taken back does not work");
    await a.click("关闭");
  },
  async phone() {
    await makeLink(1);
    await a.size(390, 844, true);
    const fits = () => a.run("document.documentElement.scrollWidth <= innerWidth && [...document.querySelectorAll('dialog')].every((d) => d.scrollWidth <= d.clientWidth)");
    check(await fits(), "nothing is wider than a phone");
    await picture(a, "phone-group");
    await a.click("关闭");
    check(await fits(), "nor is the page");
    await picture(a, "phone-page");
    await a.size(1280, 860);
    await b.run("fetch('/api/auth/logout', { method: 'POST' })");
    await b.size(390, 844, true);
    await b.open("about:blank");
    await b.open(`${SITE}/invite#token=${"x".repeat(43)}`);
    await b.sees("我没有账号");
    await picture(b, "phone-invited");
    await b.size(1280, 860);
  },
  async guessing() {
    // The browser of the guest has never been logged in as the owner.
    await b.open(`${SITE}/`);
    for (let i = 0; i < 5; i++) {
      await b.until("Boolean(document.activeElement?.type === 'email' || document.querySelector('.bad'))");
      await focus(b, "input[type=email]");
      await fillIn(b, [owner.email, "not the password"]);
      await b.until("!document.querySelector('form button[type=submit]').disabled && Boolean(document.querySelector('.bad'))");
      await sleep(150);
    }
    await focus(b, "input[type=email]");
    await fillIn(b, [owner.email, owner.password]);
    await b.sees("输错的次数太多了，请过 1 分钟再试");
    check(true, "after five wrong ones even the right password has to wait");
    await picture(b, "too-many-guesses");
    compose(["restart", "backend"]);
    compose(["up", "-d", "--no-recreate", "--wait", "backend"]);
    const code = await b.run(`fetch('/api/auth/login', { method: 'POST', body: new URLSearchParams({ username: ${JSON.stringify(owner.email.toUpperCase())}, password: 'x' }) }).then((r) => r.status)`);
    check(code === 429, "also after a restart of the backend, and in capital letters");
    await a.click("退出");
    await login(a, owner);
    await a.sees("只给自己看的笔记");
    check(true, "the owner still gets in with the browser that was used before");
  },
  async counting() {
    const today = "(now() at time zone 'Asia/Shanghai')::date";
    const used = (n) =>
      sql(`insert into question_days (user_id, day, questions) select id, ${today}, ${n} from users where email = '${owner.email}' on conflict (user_id, day) do update set questions = ${n}`);
    used(94);
    await a.open(`${SITE}/`);
    await a.sees("今天还能问 6 次");
    await ask(a, "弹性网络和单独的套索回归比，好处和代价各是什么？");
    await a.sees("今天还能问 5 次");
    check(true, "near the end it says how many questions are left");
    used(100);
    const calls = sql("select count(*) from api_calls");
    await ask(a, "岭回归是什么？");
    await a.sees("今天的 100 次提问用完了");
    check((await words(a)).includes("00:00（北京时间"), "and when one may go on");
    check(sql("select count(*) from api_calls") === calls, "nothing was asked of the large model");
    await picture(a, "no-more-today");
  },
  async dissolving() {
    await a.click("小组");
    await focus(a, "dialog input[name=name]");
    await a.type("临时小组");
    await a.press("Enter");
    await a.sees("成员，1 人");
    await a.click("解散这个小组");
    await a.sees("包括别人传的，不能恢复");
    await confirm(a);
    await a.until("!document.querySelector('dialog') && !document.body.innerText.includes('临时小组')");
    check((await chosenSpace(a)) === "个人空间", "a dissolved group is gone, and one is back at home");
    const left = await a.run("[...document.querySelectorAll('header option')].map((o) => o.textContent).join()");
    check(left === "个人空间,小组：青藤工作室", "the other group is still there");
  },
  async nothingKept() {
    const logs = compose(["logs", "--no-color"]);
    const found = [...secrets, owner.password, guest.password, owner.email, guest.email].filter((text) => logs.includes(text));
    check(found.length === 0, `no secret, password or address in ${logs.split("\n").length} lines of the logs`);
    const rows = sql("select coalesce(string_agg(t::text, ' '), '') from (select i::text from invitations i union all select a::text from attempts a) t");
    check(!secrets.some((text) => rows.includes(text)) && !rows.includes("@"), "nor in the tables of the links and the attempts");
    for (const browser of [a, b]) {
      check(!browser.requests.some((url) => secrets.some((text) => url.includes(text))), "no secret in any address that was asked for");
      const { asked, complaints } = strangeIn(browser);
      check(asked.length === 0 && complaints.length === 0, `nothing asked of anybody else, no complaints ${[...asked, ...complaints].join("; ").slice(0, 300)}`);
    }
  },
};

try {
  for (const [name, step] of Object.entries(steps)) {
    console.log(name);
    await step();
  }
  console.log(`${checks} checks, pictures in ${shots}`);
} catch (error) {
  console.error(String(error), a.complaints.slice(-2), b.complaints.slice(-2));
  await a.picture(join(shots, "failed-a.png")).catch(() => {});
  await b.picture(join(shots, "failed-b.png")).catch(() => {});
  process.exitCode = 1;
} finally {
  await a.stop();
  await b.stop();
  rmSync(files, { recursive: true, force: true });
}

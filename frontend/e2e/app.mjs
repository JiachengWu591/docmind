// What the walks share: the real application under a project name of its own, and the checks.
import { spawnSync } from "node:child_process";
import { mkdirSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

export const REPO = join(dirname(fileURLToPath(import.meta.url)), "..", "..");
export const SITE = process.env.SITE ?? "http://localhost:3000";
const PROJECT = process.env.PROJECT;
if (!PROJECT) throw new Error("set PROJECT to a docker compose project that is only for this");

/** The folder for the pictures: the first argument, or one under data/, which git ignores. */
export function picturesIn(folder) {
  const shots = resolve(process.argv[2] ?? join(REPO, "data/reports/p5/web", folder));
  mkdirSync(shots, { recursive: true });
  return shots;
}

export function compose(args, input) {
  const done = spawnSync("docker", ["compose", "-p", PROJECT, ...args], {
    cwd: REPO,
    input,
    encoding: "utf8",
    maxBuffer: 64 * 1024 * 1024,
  });
  if (done.status !== 0) throw new Error(`docker compose ${args[0]}: ${done.stderr}`);
  return done.stdout;
}
export const sql = (text) =>
  compose(["exec", "-T", "db", "psql", "-U", "docmind", "-tAc", text]).trim();
export const cli = (args, input) =>
  compose(["exec", "-T", "backend", "python", "-m", "app.cli", ...args], input);

export let checks = 0;
export function check(good, what) {
  checks += 1;
  if (!good) throw new Error(`not so: ${what}`);
  console.log(`  ok  ${what}`);
}

/** What a browser asked of anybody else, and what it complained about without being made to. */
export function strangeIn(browser) {
  const outside = browser.requests.filter(
    (url) => !url.startsWith(`${SITE}/`) && !/^(blob:|data:|about:)/.test(url),
  );
  const expected = /status of (4\d\d|50[23])|example\.com|Content Security Policy|ERR_/;
  return {
    asked: outside.filter((url) => !url.startsWith("https://example.com/")),
    complaints: browser.complaints.filter((text) => !expected.test(text)),
  };
}

import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

import { describe, expect, it } from "vitest";

import { codeOf, refused } from "./api";
import {
  again,
  ApiError,
  explain,
  explainFailure,
  explainProblem,
  isExpired,
  isOver,
} from "./errors";

const backend = fileURLToPath(new URL("../../backend/app/", import.meta.url));
const source = (name: string) => readFileSync(join(backend, name), "utf8");

/** Refusals that this page never causes, or that it words itself. */
const ELSEWHERE = new Set([
  // POST /spaces/{space_id}/members: the page sends links instead.
  "USER_NOT_FOUND",
  "ALREADY_MEMBER",
]);

describe("what went wrong", () => {
  it("has words for every refusal of the backend", () => {
    const codes = new Set<string>();
    for (const name of readdirSync(backend).filter((file) => file.endsWith(".py"))) {
      const refusals = source(name).matchAll(
        /(?:HTTP_\d+_\w+,\s*(?:\{"code": )?|"detail": )"([A-Z][A-Z_]+)"/g,
      );
      for (const [, code] of refusals) codes.add(code);
    }
    expect(codes.size).toBeGreaterThan(15);
    for (const code of codes) {
      if (ELSEWHERE.has(code)) continue;
      const said = explain(new ApiError(418, code), "没有做成");
      expect(said, code).not.toContain("418");
      expect(said, code).not.toContain(code);
    }
  });

  it("has words for every way a document can fail or be incomplete", () => {
    const models = source("models.py");
    const values = (name: string) => {
      const body = models.split(`class ${name}(`)[1].split("\n\n\n")[0];
      return [...body.matchAll(/^ {4}[A-Z_]+ = "(\w+)"/gm)].map((match) => match[1]);
    };
    const [failures, problems] = [values("FailureReason"), values("PageProblem")];
    expect([failures.length, problems.length]).toEqual([8, 3]);
    expect(new Set(failures.map(explainFailure)).size).toBe(8);
    expect(failures.map(explainFailure)).not.toContain(explainFailure(null));
    expect(new Set(problems.map(explainProblem)).size).toBe(3);
    expect(problems.map(explainProblem)).not.toContain(explainProblem("?"));
  });

  it("tells the cases apart that need different things to be done", () => {
    const codes = ["ANSWER_REJECTED", "BUDGET_EXHAUSTED", "BACKEND_UNAVAILABLE", "OFFLINE"];
    const said = codes.map((code) => explain(new ApiError(500, code), "没有问到"));
    expect(new Set(said).size).toBe(codes.length);
    expect(said[0]).toContain("出处检查");
    expect(said[1]).toContain("额度");
  });

  it("says when one may go on, in Beijing and where one is", async () => {
    const at = "2026-12-18T16:00:00+00:00";
    const detail = { code: "DAILY_LIMIT", limit: 100, again_at: at };
    const said = explain(await refused(Response.json({ detail }, { status: 429 })), "没有问到");
    expect(said).toContain("今天的 100 次提问用完了，12月19日 00:00（北京时间");
    expect(again(at, "Asia/Shanghai")).toBe("12月19日 00:00（北京时间）");
    expect(again(at, "Europe/Berlin")).toBe("12月19日 00:00（北京时间，你这里是 12月18日 17:00）");
    const wait = (seconds: unknown) =>
      explain(new ApiError(429, "TOO_MANY_ATTEMPTS", { seconds }), "没有登录成功");
    expect(wait(60)).toContain("过 1 分钟");
    expect(wait(61)).toContain("过 2 分钟");
    expect(wait(undefined)).toContain("过 15 分钟");
  });

  it("says nothing about why a link does not work", () => {
    const said = explain(new ApiError(404, "INVITATION_NOT_VALID"), "没有加入");
    for (const reason of ["过期", "作废", "用完", "有账号"]) expect(said).toContain(reason);
  });

  it("never shows what it does not know as it came", () => {
    const said = explain(new ApiError(500, "<b>Traceback</b>"), "没有删掉");
    expect(said).toBe("没有删掉（错误 500）。再试一次，还不行就看看后台的日志。");
    expect(explain(new Error("secret"), "没有删掉")).not.toContain("secret");
  });

  it("only takes a 401 for a login that no longer counts", () => {
    expect(isExpired(new ApiError(401, "Unauthorized"))).toBe(true);
    expect(isExpired(new ApiError(400, "LOGIN_BAD_CREDENTIALS"))).toBe(false);
    expect(isExpired(new TypeError("x"))).toBe(false);
  });

  it("takes everything away when the login or the group is over, and only then", () => {
    expect(isOver(new ApiError(401, "Unauthorized"))).toBe(true);
    expect(isOver(new ApiError(404, "SPACE_NOT_FOUND"))).toBe(true);
    expect(isOver(new ApiError(404, "DOCUMENT_NOT_FOUND"))).toBe(false);
    expect(isOver(new ApiError(0, "OFFLINE"))).toBe(false);
  });

  it("finds the code in every form the backend uses", () => {
    expect(codeOf({ detail: "FILE_TOO_LARGE" })).toBe("FILE_TOO_LARGE");
    expect(codeOf({ detail: { code: "ALREADY_UPLOADED", document_id: "1" } })).toBe(
      "ALREADY_UPLOADED",
    );
    for (const other of [null, "text", {}, { detail: [{ msg: "x" }] }]) {
      expect(codeOf(other)).toBe("");
    }
  });
});

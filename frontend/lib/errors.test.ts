import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

import { describe, expect, it } from "vitest";

import { codeOf } from "./api";
import { ApiError, explain, explainFailure, explainProblem, isExpired } from "./errors";

const backend = fileURLToPath(new URL("../../backend/app/", import.meta.url));
const source = (name: string) => readFileSync(join(backend, name), "utf8");

/** Refusals that this page never causes, or that it words itself. */
const ELSEWHERE = new Set([
  // Groups: their pages come later.
  "OWNER_REQUIRED",
  "PERSONAL_SPACE",
  "USER_NOT_FOUND",
  "ALREADY_MEMBER",
  "OWNER_CANNOT_LEAVE",
  "MEMBER_NOT_FOUND",
  // components/ResetPassword.tsx
  "RESET_PASSWORD_INVALID_PASSWORD",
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

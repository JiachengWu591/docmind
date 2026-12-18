import { describe, expect, it } from "vitest";

import { contentSecurityPolicy } from "./policy";

const policy = contentSecurityPolicy("abc");
const rules = new Map(
  policy.split("; ").map((rule) => {
    const [name, ...values] = rule.split(" ");
    return [name, values] as const;
  }),
);

describe("what a page may load", () => {
  it("only names this site, and no other address", () => {
    expect(policy).not.toMatch(/https?:|\*|unsafe-inline|'unsafe-eval'/);
    expect(rules.get("default-src")).toEqual(["'none'"]);
    expect(rules.get("connect-src")).toEqual(["'self'"]);
    expect(rules.get("img-src")).toEqual(["'self'", "blob:", "data:"]);
    expect(rules.get("form-action")).toEqual(["'self'"]);
    expect(rules.get("frame-ancestors")).toEqual(["'none'"]);
  });

  it("only runs scripts that carry the number of this one page", () => {
    expect(rules.get("script-src")).toContain("'nonce-abc'");
  });
});

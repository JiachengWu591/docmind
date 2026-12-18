import { createServer, type IncomingMessage, type Server } from "node:http";
import type { AddressInfo } from "node:net";

import { afterAll, beforeAll, describe, expect, it } from "vitest";

import { forward, target } from "./forward";

let server: Server;
let base: string;
let seen: { method?: string; url?: string; headers: IncomingMessage["headers"]; bytes: number };

beforeAll(async () => {
  server = createServer(async (request, response) => {
    let bytes = 0;
    for await (const piece of request) bytes += (piece as Buffer).length;
    seen = { method: request.method, url: request.url, headers: request.headers, bytes };
    response.setHeader("Set-Cookie", ["a=1; HttpOnly", "b=2"]);
    response.setHeader("X-Internal", "secret");
    response.setHeader("Server", "uvicorn");
    if (request.headers.range) {
      response.writeHead(206, { "Content-Range": "bytes 0-1/9", "Content-Type": "application/pdf" });
      return response.end("%P");
    }
    response.writeHead(request.url?.includes("missing") ? 404 : 200, {
      "Content-Type": "application/json",
    });
    response.end('{"detail":"X"}');
  });
  await new Promise<void>((ready) => server.listen(0, "127.0.0.1", ready));
  base = `http://127.0.0.1:${(server.address() as AddressInfo).port}`;
});
afterAll(() => void server.close());

const request = (path: string, init?: RequestInit) =>
  new Request(`http://localhost:3000/api${path}`, init);

describe("handing requests on to the backend", () => {
  it("passes on the login and the origin, and nothing it does not know", async () => {
    const headers = { cookie: "s=1", origin: "http://localhost:3000", "x-evil": "1" };
    const answer = await forward(request("/me?x=1", { headers }), base, ["me"]);
    expect(answer.status).toBe(200);
    expect(seen.url).toBe("/me?x=1");
    expect(seen.headers).toMatchObject({ cookie: "s=1", origin: "http://localhost:3000" });
    expect(seen.headers).not.toHaveProperty("x-evil");
    expect(answer.headers.getSetCookie()).toEqual(["a=1; HttpOnly", "b=2"]);
    expect(answer.headers.get("x-internal")).toBeNull();
    expect(answer.headers.get("server")).toBeNull();
    expect(answer.headers.get("cache-control")).toBe("no-store");
  });

  it("passes on a file piece by piece, with its length and its name", async () => {
    const bytes = 3 * 1024 * 1024;
    const headers = { "content-length": String(bytes), "x-filename": "%E8%8C%B6.pdf" };
    const body = new Blob([new Uint8Array(bytes)]).stream();
    const init = { method: "POST", body, headers, duplex: "half" } as RequestInit;
    const answer = await forward(request("/spaces/1/documents", init), base, [
      "spaces",
      "1",
      "documents",
    ]);
    expect(answer.status).toBe(200);
    expect(seen).toMatchObject({ method: "POST", bytes });
    expect(seen.headers["x-filename"]).toBe("%E8%8C%B6.pdf");
    expect(seen.headers["content-length"]).toBe(String(bytes));
  });

  it("passes on a part of a PDF, and refusals as they are", async () => {
    const part = await forward(request("/x", { headers: { range: "bytes=0-1" } }), base, ["x"]);
    expect([part.status, part.headers.get("content-range")]).toEqual([206, "bytes 0-1/9"]);
    const missing = await forward(request("/missing"), base, ["missing"]);
    expect([missing.status, await missing.json()]).toEqual([404, { detail: "X" }]);
  });

  it("says so if the backend is not there, without its address", async () => {
    const answer = await forward(request("/me"), "http://127.0.0.1:9", ["me"]);
    expect([answer.status, await answer.json()]).toEqual([502, { detail: "BACKEND_UNAVAILABLE" }]);
  });

  it("stays below the address of the backend", () => {
    expect(target("http://b:8000/", ["a", "b c", "x/../y"], "?q=1")).toBe(
      "http://b:8000/a/b%20c/x%2F..%2Fy?q=1",
    );
    for (const path of [["..", "x"], ["a", "."], ["", "evil.example"]]) {
      expect(target("http://b:8000", path, "")).toBeNull();
    }
  });
});

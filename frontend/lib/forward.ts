/**
 * The browser only ever talks to this site. /api/... is handed on to the backend, which nobody
 * else can reach, and which checks the login and the space of every request itself.
 */

const TO_BACKEND = [
  "accept",
  "content-length",
  "content-type",
  "cookie",
  "if-range",
  "origin",
  "range",
  "x-filename",
];
const TO_BROWSER = [
  "accept-ranges",
  "cache-control",
  "content-disposition",
  "content-length",
  "content-range",
  "content-security-policy",
  "content-type",
  "x-content-type-options",
];

/** The address at the backend, or null for a path that tries to climb. */
export function target(base: string, path: string[], search: string): string | null {
  if (path.some((part) => part === "." || part === ".." || part === "")) return null;
  return `${base.replace(/\/+$/, "")}/${path.map(encodeURIComponent).join("/")}${search}`;
}

function only(names: string[], headers: Headers): Headers {
  const kept = new Headers();
  for (const name of names) {
    const value = headers.get(name);
    if (value !== null) kept.set(name, value);
  }
  return kept;
}

function refusal(status: number, detail: string): Response {
  return Response.json({ detail }, { status, headers: { "Cache-Control": "no-store" } });
}

export async function forward(request: Request, base: string, path: string[]): Promise<Response> {
  const url = target(base, path, new URL(request.url).search);
  if (url === null) return refusal(404, "Not Found");
  const headers = only(TO_BACKEND, request.headers);
  // So that a compressed answer is not unpacked here, with headers that no longer fit it.
  headers.set("accept-encoding", "identity");
  let answer: Response;
  try {
    answer = await fetch(url, {
      method: request.method,
      headers,
      body: request.body,
      redirect: "manual",
      cache: "no-store",
      signal: request.signal,
      // Bodies are passed on piece by piece: a file of 100 MB is never held in memory.
      ...(request.body ? { duplex: "half" } : {}),
    } as RequestInit);
  } catch {
    // Nobody there, or the browser went away. The reason may hold an address, so it stays here.
    return refusal(502, "BACKEND_UNAVAILABLE");
  }
  const back = only(TO_BROWSER, answer.headers);
  for (const cookie of answer.headers.getSetCookie()) back.append("set-cookie", cookie);
  if (!back.has("cache-control")) back.set("cache-control", "no-store");
  return new Response(answer.body, { status: answer.status, headers: back });
}

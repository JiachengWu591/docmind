import { ApiError } from "./errors";
import type {
  Answer,
  Doc,
  DocDetails,
  Feedback,
  Invitation,
  Me,
  Member,
  Space,
} from "./types";

/** The code in a refusal: {"detail": "CODE"} or {"detail": {"code": "CODE", ...}}. */
export function codeOf(body: unknown): string {
  const detail = (body as { detail?: unknown } | null)?.detail;
  if (typeof detail === "string") return detail;
  const code = (detail as { code?: unknown } | null | undefined)?.code;
  return typeof code === "string" ? code : "";
}

function errorOf(status: number, body: unknown): ApiError {
  const detail = (body as { detail?: unknown } | null)?.detail;
  return new ApiError(status, codeOf(body), typeof detail === "object" ? { ...detail } : {});
}

export async function refused(response: Response): Promise<ApiError> {
  return errorOf(response.status, await response.json().catch(() => null));
}

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`/api${path}`, { credentials: "same-origin", ...init });
  } catch {
    if (init?.signal?.aborted) throw new DOMException("aborted", "AbortError");
    throw new ApiError(0, "OFFLINE");
  }
  if (!response.ok) throw await refused(response);
  return (response.status === 204 ? undefined : await response.json()) as T;
}

const json = (method: string, body: unknown): RequestInit => ({
  method,
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(body),
});

export const me = () => call<Me>("/me");
export const login = (email: string, password: string) =>
  call<void>("/auth/login", {
    method: "POST",
    body: new URLSearchParams({ username: email, password }),
  });
export const logout = () => call<void>("/auth/logout", { method: "POST" });
export const resetPassword = (token: string, password: string) =>
  call<void>("/auth/reset-password", json("POST", { token, password }));

export const register = (token: string, email: string, password: string) =>
  call<void>("/auth/register", json("POST", { token, email, password }));

export const spaces = () => call<Space[]>("/spaces");
export const createGroup = (name: string) => call<Space>("/spaces", json("POST", { name }));
export const dissolve = (space: string) => call<void>(`/spaces/${space}`, { method: "DELETE" });
export const members = (space: string) => call<Member[]>(`/spaces/${space}/members`);
export const removeMember = (space: string, user: string) =>
  call<void>(`/spaces/${space}/members/${user}`, { method: "DELETE" });
export const changeOwner = (space: string, user: string) =>
  call<void>(`/spaces/${space}/owner`, json("PUT", { user_id: user }));
export const invitations = (space: string) => call<Invitation[]>(`/spaces/${space}/invitations`);
export const invite = (space: string, days: number, uses: number) =>
  call<Invitation & { link: string }>(
    `/spaces/${space}/invitations`,
    json("POST", { days, max_uses: uses }),
  );
export const revoke = (space: string, id: string) =>
  call<void>(`/spaces/${space}/invitations/${id}`, { method: "DELETE" });
export const joinGroup = (token: string) =>
  call<Space>("/invitations/join", json("POST", { token }));

export const documents = (space: string, signal?: AbortSignal) =>
  call<Doc[]>(`/spaces/${space}/documents`, { signal });
export const documentDetails = (space: string, id: string, signal?: AbortSignal) =>
  call<DocDetails>(`/spaces/${space}/documents/${id}`, { signal });
export const deleteDocument = (space: string, id: string) =>
  call<void>(`/spaces/${space}/documents/${id}`, { method: "DELETE" });
export const pdfAddress = (space: string, id: string) => `/api/spaces/${space}/documents/${id}/pdf`;

export const ask = (space: string, question: string) =>
  call<Answer>(`/spaces/${space}/questions`, json("POST", { question }));
export const giveFeedback = (space: string, answer: string, feedback: Feedback) =>
  call<void>(`/spaces/${space}/feedback/${answer}`, json("PUT", feedback));

/** Sends a file and says how much of it is there. `fetch` cannot say that, so the old way. */
export function upload(
  space: string,
  file: File,
  onProgress: (share: number) => void,
  signal: AbortSignal,
): Promise<Doc> {
  return new Promise((resolve, reject) => {
    const request = new XMLHttpRequest();
    const body = () => {
      try {
        return JSON.parse(request.responseText) as unknown;
      } catch {
        return null;
      }
    };
    request.open("POST", `/api/spaces/${space}/documents`);
    request.setRequestHeader("X-Filename", encodeURIComponent(file.name));
    request.setRequestHeader("Content-Type", "application/octet-stream");
    request.upload.onprogress = (event) => {
      if (event.lengthComputable) onProgress(event.loaded / event.total);
    };
    request.onload = () => {
      if (request.status === 201) resolve(body() as Doc);
      else reject(errorOf(request.status, body()));
    };
    request.onerror = () => reject(new ApiError(0, "OFFLINE"));
    request.onabort = () => reject(new DOMException("aborted", "AbortError"));
    signal.addEventListener("abort", () => request.abort(), { once: true });
    request.send(file);
  });
}

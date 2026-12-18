"use client";
import createClient from "openapi-fetch";
import type { paths } from "@/api/schema";
import type { Problem } from "@/api/types";

let csrf = "";
export const setCsrf = (t: string) => {
  csrf = t;
};

/** Browser client: same-origin /api/v1 (cookie is HttpOnly; the CSRF token is held in memory and sent on every change). */
export const api = createClient<paths>({
  baseUrl: "/api/v1",
  credentials: "same-origin",
  fetch: (req) => {
    if (csrf && !["GET", "HEAD"].includes(req.method)) req.headers.set("x-csrf-token", csrf);
    return fetch(req);
  },
});

export function problem(error: unknown): string {
  const p = (error ?? {}) as Problem;
  return p.detail ?? p.title ?? "Something went wrong. Please try again.";
}

/** A non-HttpOnly marker that this browser has signed in. It carries no authority: the server still checks the real cookie. */
export const hasSessionHint = () => document.cookie.split("; ").includes("jeted_hint=1");
export const setSessionHint = () => {
  document.cookie = "jeted_hint=1; path=/; SameSite=Lax";
};
export const clearSessionHint = () => {
  document.cookie = "jeted_hint=; path=/; Max-Age=0; SameSite=Lax";
};

export type Reply<T> = { ok: boolean; status: number; data: T | null; problem: Problem & Record<string, unknown> };

async function send<T>(method: string, path: string, body?: BodyInit | null, headers: Record<string, string> = {}): Promise<Reply<T>> {
  try {
    const r = await fetch(`/api/v1${path}`, { method, body, credentials: "same-origin", headers: { ...(csrf ? { "x-csrf-token": csrf } : {}), ...headers } });
    const text = await r.text();
    let json: unknown = null;
    try { json = text ? JSON.parse(text) : null; } catch { /* not JSON */ }
    return r.ok
      ? { ok: true, status: r.status, data: json as T, problem: {} }
      : { ok: false, status: r.status, data: null, problem: (json ?? {}) as Reply<T>["problem"] };
  } catch {
    return { ok: false, status: 0, data: null, problem: { detail: "The server could not be reached. Check your connection and try again." } };
  }
}

/** JSON request with the CSRF header; never throws — network failure comes back as status 0. */
export const call = <T = unknown>(method: "GET" | "POST" | "PUT" | "PATCH", path: string, json?: unknown) =>
  send<T>(method, path, json === undefined ? null : JSON.stringify(json), json === undefined ? {} : { "content-type": "application/json" });

/** Raw-body upload, as the API expects (`application/octet-stream`; kind and filename in the query). */
export const upload = <T = unknown>(manuscriptId: string, kind: string, file: File) =>
  send<T>(
    "POST",
    `/manuscripts/${manuscriptId}/files?kind=${encodeURIComponent(kind)}&filename=${encodeURIComponent(file.name)}`,
    file,
    { "content-type": "application/octet-stream" },
  );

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

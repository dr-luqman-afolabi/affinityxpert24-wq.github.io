import createClient from "openapi-fetch";
import type { paths } from "@/api/schema";

/** Server-side client for the public, cached endpoints (no cookies are ever forwarded from here). */
export const serverApi = createClient<paths>({
  baseUrl: `${process.env.JETED_API_URL ?? "http://127.0.0.1:8000"}/api/v1`,
  headers: { "x-journal": process.env.JETED_JOURNAL ?? "JETED" },
  fetch: (req) => fetch(req, { next: { revalidate: 60 } }),
});

/** The API being down must degrade a page, never crash it. */
export async function safe<T>(call: Promise<{ data?: unknown; response: Response }>): Promise<{ data: T | null; status: number }> {
  try {
    const r = await call;
    return { data: r.response.ok ? (r.data as T) : null, status: r.response.status };
  } catch {
    return { data: null, status: 0 };
  }
}

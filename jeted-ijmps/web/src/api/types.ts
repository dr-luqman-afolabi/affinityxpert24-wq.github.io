/** Response shapes the frontend relies on. The OpenAPI file types requests and paths but most responses are described in words
 *  only, so these are written by hand; the end-to-end test against the real API is what keeps them honest. */
export type Author = { name: string; affiliation: string; orcid: string | null };
export type Article = {
  id: string;
  title: string;
  abstract: string;
  keywords: string[];
  authors: Author[];
  issue: { volume: number; number: number; year: number; label: string };
  article_no: number;
  pages: string | null;
  doi: string | null;
  doi_url: string | null;
  license: string;
  published_at: string;
  subject: string | null;
  retracted: boolean;
  links: { html: string; pdf: string; xml: string | null };
};
export type ArticlePage = { items: Article[]; page: number; per_page: number; has_more: boolean };
export type SessionState = {
  status: "ok" | "mfa_required" | "mfa_enrollment_required";
  csrf_token: string;
  user?: { id: string; name?: string; email?: string; roles: string[]; journal?: string };
};
export type ManuscriptItem = {
  id: string;
  tracking_no: string;
  state: string;
  round: number;
  received_at: string | null;
  updated_at: string;
  view: string;
  title?: string;
};
export type Tracker = {
  tracking_no: string;
  state: string;
  round: number;
  steps: { label: string; status: "done" | "current" | "pending"; at: string | null }[];
  next_action: { label: string; owner: string; due_at: string; overdue: boolean } | null;
  review_progress?: { reviewers_confirmed: number; invitations_pending: number; reports_received: number };
};
export type Problem = { code?: string; detail?: string; title?: string; status?: number };

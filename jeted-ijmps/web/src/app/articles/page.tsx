import Link from "next/link";
import type { Metadata } from "next";
import { safe, serverApi } from "@/lib/server-api";
import type { ArticlePage } from "@/api/types";
import { ArticleCard } from "@/components/ArticleCard";

export const metadata: Metadata = { title: "Articles" };

export default async function Articles({ searchParams }: { searchParams: Promise<{ q?: string; page?: string }> }) {
  const sp = await searchParams;
  const q = sp.q && sp.q.length >= 2 ? sp.q.slice(0, 100) : undefined;
  const page = Math.max(1, Number.parseInt(sp.page ?? "1", 10) || 1);
  const { data: res } = await safe<ArticlePage>(serverApi.GET("/public/articles", { params: { query: { q, page, per_page: 20 } } }));
  return (
    <>
      <h1>Articles</h1>
      <form action="/articles" role="search" className="row">
        <label htmlFor="q" style={{ margin: 0 }}>Search title or abstract</label>
        <input id="q" name="q" defaultValue={q ?? ""} minLength={2} maxLength={100} />
        <button className="btn" type="submit">Search</button>
      </form>
      {!res ? <p className="notice error">The article list could not be loaded. Please try again shortly.</p> : null}
      {res && res.items.length === 0 ? <p className="muted">No articles found.</p> : res?.items.map((a) => <ArticleCard key={a.id} a={a} />)}
      <p className="row">
        {page > 1 ? <Link href={{ pathname: "/articles", query: { q, page: page - 1 } }}>← Previous</Link> : null}
        {res?.has_more ? <Link href={{ pathname: "/articles", query: { q, page: page + 1 } }}>Next →</Link> : null}
      </p>
    </>
  );
}

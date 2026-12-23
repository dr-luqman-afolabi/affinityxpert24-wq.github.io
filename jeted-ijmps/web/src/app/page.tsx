import Link from "next/link";
import { safe, serverApi } from "@/lib/server-api";
import type { ArticlePage } from "@/api/types";
import { ArticleCard } from "@/components/ArticleCard";

export const dynamic = "force-dynamic"; // rendered per request, so a build never needs the API

export default async function Home() {
  const { data } = await safe<ArticlePage>(serverApi.GET("/public/articles", { params: { query: { per_page: 5 } } }));
  const items = data?.items ?? [];
  return (
    <>
      <h1>Journal of Enterprise, Technology and Economic Development</h1>
      <p>Peer-reviewed research from the University of Kigali. Submit, review and read in one place.</p>
      <div className="row">
        <Link className="btn" href="/login">Sign in to submit or review</Link>
        <Link className="btn secondary" href="/articles">Read the latest articles</Link>
      </div>
      <h2>Latest articles</h2>
      {items.length === 0 ? <p className="muted">No articles have been published yet.</p> : items.map((a) => <ArticleCard key={a.id} a={a} />)}
    </>
  );
}

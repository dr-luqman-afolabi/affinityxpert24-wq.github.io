import { notFound } from "next/navigation";
import type { Metadata } from "next";
import { safe, serverApi } from "@/lib/server-api";
import type { Article } from "@/api/types";

export const dynamic = "force-dynamic";
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

async function load(id: string): Promise<Article | null> {
  if (!UUID.test(id)) return null;
  const { data } = await safe<Article>(serverApi.GET("/public/articles/{article_id}", { params: { path: { article_id: id } } }));
  return data;
}

/** Google Scholar's inclusion guidelines read these tags from the HTML the server sends; they must not depend on client JavaScript. */
export async function generateMetadata({ params }: { params: Promise<{ id: string }> }): Promise<Metadata> {
  const a = await load((await params).id);
  if (!a) return { title: "Article not found" };
  return {
    title: a.title,
    description: a.abstract.slice(0, 300),
    other: {
      citation_title: a.title,
      citation_author: a.authors.map((x) => x.name),
      citation_publication_date: a.published_at.slice(0, 10).replaceAll("-", "/"),
      citation_journal_title: "Journal of Enterprise, Technology and Economic Development",
      citation_volume: String(a.issue.volume),
      citation_issue: String(a.issue.number),
      ...(a.doi ? { citation_doi: a.doi } : {}),
      citation_pdf_url: a.links.pdf,
      citation_abstract_html_url: a.links.html,
      citation_keywords: a.keywords,
    },
  };
}

export default async function ArticlePage({ params }: { params: Promise<{ id: string }> }) {
  const a = await load((await params).id);
  if (!a) notFound();
  return (
    <article>
      <h1>{a.title}</h1>
      <p>{a.authors.map((x, i) => <span key={i}>{i ? "; " : ""}{x.name}{x.affiliation ? ` (${x.affiliation})` : ""}</span>)}</p>
      <p className="muted">{a.issue.label} · Article {a.article_no}{a.doi ? <> · DOI <a href={a.doi_url ?? "#"}>{a.doi}</a></> : null} · {a.license}</p>
      {a.retracted ? <p className="notice error">This article has been retracted.</p> : null}
      <h2>Abstract</h2>
      <p>{a.abstract}</p>
      <p>{a.keywords.map((k) => <span className="tag" key={k}>{k}</span>)}</p>
      <p className="row">
        <a className="btn" href={a.links.pdf}>Download PDF</a>
        {a.links.xml ? <a className="btn secondary" href={a.links.xml}>JATS XML</a> : null}
        <a className="btn secondary" href={`/api/v1/public/articles/${a.id}/cite/bibtex`}>BibTeX</a>
        <a className="btn secondary" href={`/api/v1/public/articles/${a.id}/cite/ris`}>RIS</a>
      </p>
    </article>
  );
}

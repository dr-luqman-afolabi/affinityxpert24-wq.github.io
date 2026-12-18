import Link from "next/link";
import type { Article } from "@/api/types";

export function ArticleCard({ a }: { a: Article }) {
  return (
    <article className="card">
      <h3 style={{ margin: "0 0 4px" }}><Link href={`/articles/${a.id}`}>{a.title}</Link></h3>
      <div className="muted">{a.authors.map((x) => x.name).join(", ")}</div>
      <div className="muted">{a.issue.label}{a.doi ? ` · DOI ${a.doi}` : ""}</div>
    </article>
  );
}

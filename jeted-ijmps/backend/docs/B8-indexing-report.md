# B8 slice 1: Indexing Readiness Dashboard and citation formats

## What was built
* **Dashboard** (`GET/PUT /api/v1/admin/indexing`, prototype page `#/indexing`, Editor-in-Chief and admins only): the eight services from the brief (ISSN, Crossref, Google Scholar, OpenAlex, DOAJ, AJOL, Scopus, Web of Science), each with its stage label, a requirement-by-requirement checklist, documents to prepare and an application deadline; plus the ten monitored measures (regularity, DOI success, metadata completeness, board diversity, international authors, review turnaround, citation performance, ethics compliance, eligibility, broken links and harvest errors).
* **Honest by construction.** Every fact is `met`, `not_met`, `unknown` (the system holds no data, or a person must confirm it) or `not_connected`. An unknown is never shown as met. The best verdict is "ready to apply"; the word "eligible" is never used for an index's decision. Nothing contacts an index, Crossref or any other site.
* **Measured from the real record** (live system): published articles (metadata completeness, ORCID share, licence), DOI deposits (accepted vs prepared vs failed), issues published in the last 12 months, our own article pages (citation tags, PDF link) and our own OAI-PMH feed (asked for every record, protocol errors flagged), reviews per decided paper, median days to first decision (hidden below 5 papers), retraction notices.
* **Recorded by people** (`PUT`): issues planned per year, the editorial board (name, institution, country), confirmations the system cannot see (peer-review page published, ethics statement published, fees stated, English abstracts, AJOL download permission, African publication), the application tracker (documents and deadline per index; overdue = deadline passed with documents outstanding).
* **One definition of the checklists.** They live in `J.INDEXES` (prototype) and are exported into `policy.json` (`indexing`), so the drift check keeps prototype and backend in step.
* **APA 7 and Harvard citations** next to BibTeX and RIS: `GET /public/articles/{id}/cite/apa|harvard` and buttons on the prototype article page.

## Not built (still open from the brief)
* Citation performance and citation counts: needs an OpenAlex or Crossref feed; the network allow-list here excludes them. Shown as "not connected".
* International author participation: the submission form does not collect the author's country; shown as unknown until it does.
* ROR identifiers: authors have no ROR field in the submission form.
* Social media announcements, email alerts to subscribers (needs a subscriber list, consent and unsubscribe), institutional repository records, article-level download statistics, and university research performance reports.
* Checking links to other websites; broken-link checks cover our own pages and feed only.

## Sources and caveats
The per-index requirements are summarised from public guidance found through search summaries on 2026-12-16 (Scopus content policy, DOAJ application guide, AJOL resources page and the Clarivate evaluation pages); the full policy texts were not read. Items labelled "project benchmark" (a board spanning 3 countries, 95% metadata completeness, 90-day review turnaround) are this project's own targets, not any index's rule. Every checklist must be re-checked against the index's own page before applying. Nothing here can guarantee indexing, and improvements in university rankings cannot be guaranteed.

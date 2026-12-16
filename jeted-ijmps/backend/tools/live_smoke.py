"""DEV ONLY live smoke test: drives a RUNNING server over real HTTP (cookies, CSRF, MFA, uploads) through B1-B3.

Prerequisites (see docs/LOCALHOST.md): migrated database, journal + admin created with the CLI, API running.

    JETED_SMOKE_BASE=http://127.0.0.1:8765 JETED_SMOKE_DB=postgresql://postgres@127.0.0.1:54329/jeted_live \
    JETED_SMOKE_ADMIN_EMAIL=... JETED_SMOKE_ADMIN_PASSWORD=... python tools/live_smoke.py

Emailed links are read from the email_outbox table BEFORE the worker runs (the worker blanks bodies once sent). The worker is
started as a real separate process (`python -m app.cli worker --once`), so export the same JETED_* settings the API uses. Run from the backend directory.
Reviewer invitation links are read from the same table; everything else (invite, decline without login, accept, reports) is HTTP.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path
from typing import Any

import httpx
import psycopg
import pyotp

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.pubmeta import crossref
from tests.docfiles import make_docx, make_pdf

BASE = os.environ.get("JETED_SMOKE_BASE", "http://127.0.0.1:8765")
DB = os.environ["JETED_SMOKE_DB"]
ADMIN_EMAIL = os.environ["JETED_SMOKE_ADMIN_EMAIL"]
ADMIN_PW = os.environ["JETED_SMOKE_ADMIN_PASSWORD"]
PW = "Maple-Harbour-Quartz-7421"
RUN = uuid.uuid4().hex[:6]
results: list[tuple[bool, str]] = []
REPORT = {
    "scores": {"originality": 4, "methodology": 3, "significance": 4, "clarity": 5},
    "comments_to_author": "The sampling frame needs a clearer justification and the regression tables need robust errors.",
    "comments_to_editor": "Sound overall.",
    "recommendation": "minor",
}


def check(ok: bool, what: str, extra: object = "") -> None:
    results.append((ok, what))
    print(("  PASS  " if ok else "  FAIL  ") + what + ("" if ok or not extra else f"   -> {extra}"))


class Session:
    def __init__(self, label: str) -> None:
        self.label, self.csrf = label, ""
        self.c = httpx.Client(base_url=BASE + "/api/v1", timeout=30)

    def req(self, method: str, path: str, **kw: Any) -> httpx.Response:
        h = {"x-csrf-token": self.csrf, **kw.pop("headers", {})}
        return self.c.request(method, path, headers=h, **kw)

    def get(self, p: str, **kw: Any) -> httpx.Response:
        return self.req("GET", p, **kw)

    def post(self, p: str, **kw: Any) -> httpx.Response:
        return self.req("POST", p, **kw)

    def login(self, email: str, password: str) -> dict[str, Any]:
        r = self.post("/auth/login", json={"email": email, "password": password})
        assert r.status_code == 200, (self.label, r.status_code, r.text)
        body: dict[str, Any] = r.json()
        self.csrf = body["csrf_token"]
        return body

    def enrol_mfa(self) -> str:
        secret = self.post("/auth/mfa/enroll").json()["secret"]
        r = self.post("/auth/mfa/confirm", json={"code": pyotp.TOTP(secret).now()})
        assert r.status_code == 200, r.text
        self.csrf = r.json()["csrf_token"]
        return str(secret)


def outbox_token(db: psycopg.Connection, email: str) -> str:
    row = db.execute(
        "SELECT body FROM email_outbox WHERE to_address = %s AND template = 'verify_email' ORDER BY id DESC LIMIT 1",
        (email,),
    ).fetchone()
    assert row, f"no verification email queued for {email}"
    m = re.search(r"token=([\w\-]+)", row[0])
    assert m
    return m.group(1)


def register(db: psycopg.Connection, name: str, email: str, **extra: Any) -> None:
    r = httpx.post(
        BASE + "/api/v1/auth/register",
        json={"name": name, "email": email, "password": PW, "affiliation": "University of Kigali", "accept_terms": True}
        | extra,
        timeout=30,
    )
    assert r.status_code == 202, r.text
    r = httpx.post(BASE + "/api/v1/auth/verify-email", json={"token": outbox_token(db, email)}, timeout=30)
    assert r.status_code == 204, r.text


def review_token(db: psycopg.Connection, email: str) -> str:
    row = db.execute(
        "SELECT body FROM email_outbox WHERE to_address = %s AND template = 'review_invitation' ORDER BY id DESC LIMIT 1",
        (email,),
    ).fetchone()
    assert row, f"no review invitation queued for {email}"
    m = re.search(r"token=([\w\-]+)", row[0])
    assert m
    return m.group(1)


MAIL_DIR = tempfile.mkdtemp(prefix="jeted-smoke-mail-")


def run_worker(*extra: str) -> dict[str, object]:
    """A fresh OS process each time = a worker restart. Returns what the CLI printed."""
    done = subprocess.run(
        [sys.executable, "-m", "app.cli", "worker", "--once", *extra],
        capture_output=True,
        check=False,
        text=True,
        env={**os.environ, "JETED_MAIL_DIR": MAIL_DIR, "JETED_MAIL_TRANSPORT": "file"},
        cwd=Path(__file__).resolve().parent.parent,
        timeout=120,
    )
    assert done.returncode == 0, done.stderr[-600:]
    import ast

    return ast.literal_eval(done.stdout.strip().splitlines()[-1])  # type: ignore[no-any-return]


def inbox_texts(sess: Session) -> list[str]:
    return [i["text"] for i in sess.get("/notifications", params={"limit": 100}).json()["items"]]


def state(db: psycopg.Connection, ms: str) -> str:
    return str(db.execute("SELECT state::text FROM manuscripts WHERE id = %s", (ms,)).fetchone()[0])  # type: ignore[index]


def main() -> int:
    db = psycopg.connect(DB, autocommit=True)
    print(f"Live smoke against {BASE}  (run {RUN})\n")

    print("1. Public surface")
    r = httpx.get(BASE + "/api/v1/me", timeout=30)
    check(
        r.status_code == 401 and r.headers["content-type"].startswith("application/problem+json"),
        "anonymous /me -> 401 problem+json",
    )
    check(
        r.headers.get("x-frame-options") == "DENY"
        and "default-src 'none'" in r.headers.get("content-security-policy", ""),
        "security headers present",
    )
    r = httpx.post(BASE + "/api/v1/auth/login", json={"email": "nobody@example.org", "password": "x" * 12}, timeout=30)
    check(r.status_code == 401, "wrong credentials -> 401 (same text for unknown user)")

    print("2. Accounts: register + emailed verification link (read from outbox) + roles + MFA")
    emails = {k: f"{k}.{RUN}@example.org" for k in ("author", "editor", "eic", "author2", "rev1", "rev2", "rev3")}
    names = {
        "author": "Amina Uwase",
        "editor": "Jean Mugabo",
        "eic": "Grace Ingabire",
        "author2": "Peter Habimana",
        "rev1": "Dr Ruth Kamau",
        "rev2": "Dr Samuel Okello",
        "rev3": "Dr Esther Nsengiyumva",
    }
    for k, e in emails.items():
        # editor and EiC come from other institutions: the same-institution conflict rule (correctly) blocks UoK colleagues
        register(
            db,
            names[k],
            e,
            **({"affiliation": "Makerere University"} if k in ("editor", "eic", "rev1", "rev2", "rev3") else {}),
        )
    r = httpx.post(BASE + "/api/v1/auth/login", json={"email": emails["author"], "password": PW}, timeout=30)
    check(r.status_code == 200 and r.json()["status"] == "ok", "verified author can sign in without MFA")
    adm = Session("admin")
    check(
        adm.login(ADMIN_EMAIL, ADMIN_PW)["status"] == "mfa_enrollment_required", "admin must enrol MFA at first sign-in"
    )
    adm.enrol_mfa()
    uid = {k: str(db.execute("SELECT id FROM users WHERE email = %s", (e,)).fetchone()[0]) for k, e in emails.items()}  # type: ignore[index]
    for k, role in (
        ("editor", "editor"),
        ("eic", "eic"),
        ("rev1", "reviewer"),
        ("rev2", "reviewer"),
        ("rev3", "reviewer"),
    ):
        r = adm.req("PUT", f"/admin/users/{uid[k]}/roles", json={"roles": [role]})
        check(r.status_code == 200, f"admin grants {role} role", r.text)
    for k in ("rev1", "rev2", "rev3"):  # reviewer profiles have no API until the B7 portal; seeded like the CLI would
        db.execute(
            "INSERT INTO reviewer_profiles (user_id, keywords, available, max_active) VALUES (%s, %s, true, 3)",
            (uid[k], ["enterprise", "digital payments"]),
        )
    staff: dict[str, Session] = {}
    mfa_secrets: dict[str, str] = {}
    for k in ("editor", "eic"):
        s = Session(k)
        check(s.login(emails[k], PW)["status"] == "mfa_enrollment_required", f"{k} is forced to enrol MFA")
        mfa_secrets[k] = s.enrol_mfa()
        staff[k] = s
    author, other = Session("author"), Session("author2")
    author.login(emails["author"], PW)
    other.login(emails["author2"], PW)

    print("3. Submission over HTTP")
    r = author.post("/manuscripts")
    ms = r.json()["id"]
    check(r.status_code == 201, "author creates a draft")
    r = httpx.Client(base_url=BASE + "/api/v1", cookies=author.c.cookies).post(f"/manuscripts/{ms}/submit")
    check(r.status_code in (401, 403), "state-changing call without CSRF header is refused", r.status_code)
    check(other.get(f"/manuscripts/{ms}").status_code == 404, "another author cannot see the draft (404, not 403)")
    check(
        author.req(
            "PATCH",
            f"/manuscripts/{ms}",
            json={
                "title": "Digital adoption among small enterprises in Rwanda",
                "abstract": "We study how small enterprises adopt digital payment tools and what limits adoption in practice.",
                "keywords": ["enterprise", "digital payments", "Rwanda"],
                "subject": "Enterprise development",
                "article_type": "research-article",
            },
        ).status_code
        == 200,
        "metadata saved",
    )
    r = author.req(
        "PUT",
        f"/manuscripts/{ms}/authors",
        json={
            "authors": [
                {
                    "name": "Amina Uwase",
                    "affiliation": "University of Kigali",
                    "country": "RW",
                    "email": emails["author"],
                    "corresponding": True,
                    "credit_roles": ["writing-original-draft"],
                }
            ]
        },
    )
    check(r.status_code == 200, "authors saved", r.text)
    from app.policy import get_policy

    r = author.req(
        "PUT", f"/manuscripts/{ms}/declarations", json={"accepted": {k: True for k in get_policy().declarations}}
    )
    check(r.status_code == 200, "declarations accepted", r.text)
    r = author.post(f"/manuscripts/{ms}/submit")
    check(r.status_code == 422, "submit without a manuscript file is refused", r.text[:120])
    r = author.post(
        f"/manuscripts/{ms}/files",
        params={"kind": "manuscript", "filename": "evil.docx"},
        content=b"X5O!P%@AP[4\\PZX54(P^)7CC)7}$EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*",
        headers={"content-type": "application/octet-stream"},
    )
    check(
        r.status_code in (415, 422) or (r.status_code == 201 and r.json().get("scan") != "clean"),
        "fake/EICAR upload is not accepted as clean",
        r.text[:160],
    )
    r = author.post(
        f"/manuscripts/{ms}/files",
        params={"kind": "manuscript", "filename": "paper.docx"},
        content=make_docx(),
        headers={"content-type": "application/octet-stream"},
    )
    check(r.status_code == 201 and r.json()["scan"] == "clean", "clean DOCX uploaded and scanned", r.text[:160])
    r = author.post(f"/manuscripts/{ms}/submit")
    check(r.status_code == 200, "submitted", r.text[:200])
    tracking = r.json().get("tracking_no")
    check(bool(tracking and re.fullmatch(r"JETED-\d{4}-\d{5}", tracking)), f"tracking number issued ({tracking})")
    print(f"      state after submission: {state(db, ms)}")

    print("4. Editorial workflow over HTTP (as real staff accounts with MFA)")
    ed, eic = staff["editor"], staff["eic"]
    check(
        author.post(f"/manuscripts/{ms}/screening", json={"scope": True, "format": True}).status_code in (403, 404),
        "author cannot screen",
    )
    r = ed.post(
        f"/manuscripts/{ms}/screening", json={"scope": True, "format": True, "similarity": 8.5, "notes": "In scope."}
    )
    check(r.status_code == 404, "unassigned editor cannot even see it (404)", r.status_code)
    r = eic.post(
        f"/manuscripts/{ms}/screening", json={"scope": True, "format": True, "similarity": 8.5, "notes": "In scope."}
    )
    check(r.status_code == 200, "EiC records screening (a person, not automation)", r.text[:200])
    print(f"      state: {state(db, ms)}")
    r = eic.post(f"/manuscripts/{ms}/assign-editor", json={"editor_id": uid["editor"]})
    check(r.status_code == 200, "EiC assigns the handling editor", r.text[:200])
    check(ed.get(f"/manuscripts/{ms}").status_code == 200, "assigned editor can now see it")
    check(other.get(f"/manuscripts/{ms}").status_code == 404, "unrelated author still sees nothing")
    r = ed.post(f"/manuscripts/{ms}/decision", json={"type": "accept", "letter": "Accepted without any review at all."})
    check(r.status_code == 409, "decision before review is refused (wrong state)", r.text[:120])

    print("4b. Peer review over HTTP (B4)")
    r = ed.get(f"/manuscripts/{ms}/reviewer-suggestions")
    check(r.status_code == 200 and len(r.json()) >= 3, "editor gets ranked reviewer suggestions", r.text[:160])
    asg: dict[str, str] = {}
    for k in ("rev1", "rev2", "rev3"):
        r = ed.post(f"/manuscripts/{ms}/invitations", json={"reviewer_id": uid[k]})
        check(r.status_code == 201, f"editor invites {k}", r.text[:200])
        asg[k] = r.json()["assignment_id"]
    check(state(db, ms) == "REVIEWERS_INVITED", "state is REVIEWERS_INVITED")
    check(
        author.get(f"/manuscripts/{ms}/reviews").status_code in (403, 404),
        "author cannot list reviews/reviewer identities",
    )
    tok = {k: review_token(db, emails[k]) for k in ("rev1", "rev2", "rev3")}
    # exit criterion: decline works with only the emailed link -- a bare client with no cookie, no session, no CSRF
    r = httpx.post(
        BASE + "/api/v1/reviews/invitations/respond",
        json={"token": tok["rev3"], "accept": False, "reason": "Outside my area this term"},
        timeout=30,
    )
    check(
        r.status_code == 200 and r.json()["status"] == "declined", "reviewer declines WITHOUT logging in", r.text[:160]
    )
    r = httpx.post(
        BASE + "/api/v1/reviews/invitations/respond", json={"token": tok["rev3"], "accept": False}, timeout=30
    )
    check(
        r.status_code == 400 and "invalid_token" in r.text, "the used decline link is dead (single use)", r.status_code
    )
    r = httpx.post(
        BASE + "/api/v1/reviews/invitations/respond", json={"token": tok["rev1"], "accept": True}, timeout=30
    )
    check(r.status_code == 401, "accepting without signing in is refused, link stays valid", r.text[:160])
    rv: dict[str, Session] = {}
    for k in ("rev1", "rev2"):
        s_ = Session(k)
        st = s_.login(emails[k], PW)["status"]
        if st == "mfa_enrollment_required":
            s_.enrol_mfa()
        rv[k] = s_
    r = rv["rev2"].post("/reviews/invitations/respond", json={"token": tok["rev1"], "accept": True})
    check(r.status_code == 403, "another account cannot use someone else's invitation", r.text[:160])
    for k in ("rev1", "rev2"):
        r = rv[k].post("/reviews/invitations/respond", json={"token": tok[k], "accept": True})
        check(r.status_code == 200 and r.json()["status"] == "accepted", f"{k} accepts (signed in)", r.text[:160])
    check(state(db, ms) == "IN_REVIEW", "two reviewers confirmed -> system moves the paper to IN_REVIEW")
    r = rv["rev1"].get("/reviews/assignments")
    check(r.status_code == 200 and len(r.json()) == 1, "reviewer sees exactly their own assignment", r.text[:160])
    detail = rv["rev1"].get(f"/reviews/{asg['rev1']}")
    check(detail.status_code == 200, "reviewer opens the assignment", detail.text[:160])
    blob = detail.text
    check(
        "Amina Uwase" not in blob and emails["author"] not in blob and "University of Kigali" not in blob,
        "assignment view reveals nothing about the authors (double-blind)",
    )
    rr = rv["rev1"].get(f"/manuscripts/{ms}")
    check(
        rr.status_code in (403, 404) and "Digital adoption" not in rr.text,
        "reviewer cannot use the editorial manuscript endpoint",
        rr.status_code,
    )
    check(rv["rev2"].get(f"/reviews/{asg['rev1']}").status_code == 404, "reviewer cannot open a colleague's assignment")
    # This run drives a named editor's decision, so the automatic-decision rule is switched off for it. The rule itself is
    # exercised end to end over HTTP against PostgreSQL by tests/test_autodecide.py.
    db.execute(
        "UPDATE journals SET settings = settings || jsonb_build_object('automation', "
        "coalesce(settings->'automation', '{}'::jsonb) || '{\"autoDecide\": false}'::jsonb)"
    )
    r = rv["rev1"].post(f"/reviews/{asg['rev1']}/report", json={**REPORT, "comments_to_author": "too short"})
    check(r.status_code == 422, "a thin report is refused", r.text[:120])
    for k in ("rev1", "rev2"):
        r = rv[k].post(f"/reviews/{asg[k]}/report", json={**REPORT, "comments_to_editor": f"CONFIDENTIAL {k}"})
        check(r.status_code in (200, 201), f"{k} submits a report", r.text[:160])
    r = rv["rev1"].post(f"/reviews/{asg['rev1']}/report", json=REPORT)
    check(r.status_code == 409, "a report cannot be submitted twice", r.text[:120])
    check(state(db, ms) == "DECISION_PENDING", "last report in -> system moves the paper to DECISION_PENDING")
    r = ed.get(f"/manuscripts/{ms}/reviews")
    check(
        r.status_code == 200
        and sorted(i["status"] for i in r.json()["items"]) == ["declined", "submitted", "submitted"]
        and "CONFIDENTIAL rev1" in r.text,
        "editor reads reports with identities",
        r.text[:160],
    )
    check(
        "Reviewer 1" not in author.get(f"/manuscripts/{ms}").text,
        "author sees no reviewer comments before the editor decides",
    )

    print("4c. Deadline ladder by a real worker process (one stage deadline set to 0 days so it is due now)")
    db.execute("UPDATE journals SET settings = jsonb_set(settings, '{deadlines}', '{\"decision\": 0}')")
    before = len([t for t in inbox_texts(ed) if t.startswith("Due today:")])
    first = run_worker("--only", "reminders")
    check(
        first["reminders"] == {"reminders": 1, "skipped": 1, "errors": 0},
        "worker run 1: one reminder sent, earlier step skipped",
        first,
    )
    for n in (2, 3):  # each is a brand-new process: a restart
        again = run_worker("--only", "reminders")
        check(again["reminders"]["reminders"] == 0, f"worker run {n} (restart): nothing is sent again", again)
    got = [t for t in inbox_texts(ed) if t.startswith("Due today:")]
    check(
        len(got) == before + 1 and "Final editorial decision" in got[0],
        "handling editor has exactly one 'Due today' reminder in-app",
    )
    check(
        not any("Due today" in t for t in inbox_texts(author)), "the author is told nothing about the editor's deadline"
    )
    db.execute("UPDATE journals SET settings = settings - 'deadlines'")
    r = ed.post(
        f"/manuscripts/{ms}/decision",
        json={"type": "minor", "letter": "Please address the reviewers' comments on the sampling frame."},
    )
    check(r.status_code == 200, "minor-revision decision with letter", r.text[:200])
    check(state(db, ms) == "MINOR_REVISION", "state is MINOR_REVISION")
    body = author.get(f"/manuscripts/{ms}").text
    check(
        "Reviewer 1" in body and "Dr Ruth Kamau" not in body and "CONFIDENTIAL" not in body,
        "after the decision the author sees anonymised comments only",
    )
    r = author.post(
        f"/manuscripts/{ms}/revision", json={"response": "We have revised the sampling section as requested."}
    )
    check(r.status_code == 422, "revision without a revised file is refused", r.text[:120])
    r = author.post(
        f"/manuscripts/{ms}/files",
        params={"kind": "manuscript", "filename": "revised.docx"},
        content=make_docx(body="Revised study."),
        headers={"content-type": "application/octet-stream"},
    )
    check(r.status_code == 201, "revised file uploaded (round 2)", r.text[:160])
    r = author.post(
        f"/manuscripts/{ms}/revision", json={"response": "We have revised the sampling section as requested."}
    )
    check(r.status_code == 200, "revision submitted", r.text[:200])
    r = ed.post(f"/manuscripts/{ms}/to-decision")
    check(r.status_code == 200, "editor moves revised paper to decision")
    r = ed.post(
        f"/manuscripts/{ms}/decision",
        json={"type": "accept", "letter": "The revision resolves every concern; accepted."},
    )
    check(r.status_code == 200, "accept decision", r.text[:160])
    check(state(db, ms) in ("ACCEPTED", "IN_PRODUCTION"), f"state is {state(db, ms)}")
    r = author.post(f"/manuscripts/{ms}/messages", json={"body": "Thank you. When will proofs arrive?"})
    check(r.status_code == 201, "author writes to the editorial office", r.text[:120])
    check(len(ed.get(f"/manuscripts/{ms}/messages").json()) >= 1, "editor sees the message")

    print("6. B5: tracker, inbox, analytics, public statistics, mail worker, bounces")
    t = author.get(f"/manuscripts/{ms}/tracker")
    check(t.status_code == 200 and len(t.json()["steps"]) == 7, "author's seven-step tracker", t.text[:120])
    check(
        all(x not in t.text for x in (emails["rev1"], emails["rev2"], "Dr Ruth Kamau", "Dr Samuel Okello")),
        "tracker names no reviewer",
    )
    n = author.get("/notifications").json()
    check(n["unread"] > 0 and len(n["items"]) > 0, "author's inbox has notifications", n["unread"])
    check(author.post(f"/notifications/{n['items'][0]['id']}/read").status_code == 200, "author marks one read")
    check(
        other.post(f"/notifications/{n['items'][0]['id']}/read").status_code == 404,
        "someone else's notification is a 404",
    )
    ps = httpx.get(BASE + "/api/v1/public/stats", timeout=30)
    check(
        ps.status_code == 200 and ps.json()["minimum_cell_size"] == 5 and ps.json()["submissions"]["total"] is None,
        "public statistics: a single manuscript is a small cell, so the total is withheld",
        ps.text[:200],
    )
    check(
        ps.json()["acceptance_rate"] is None and "Digital adoption" not in ps.text, "public stats: no rate, no titles"
    )
    check(eic.get("/analytics/summary").json()["scope"] == "journal", "EiC analytics: whole journal")
    check(ed.get("/analytics/summary").json()["scope"] == "own", "editor analytics: own manuscripts only")
    check(author.get("/analytics/summary").status_code == 403, "author cannot read analytics")
    queued = db.execute("SELECT count(*) FROM email_outbox WHERE status = 'queued'").fetchone()[0]  # type: ignore[index]
    check(queued > 0, f"mail is queued, not sent, by the API ({queued} waiting)")
    sent = run_worker("--only", "mail")["mail"]
    check(sent["sent"] > 0 and sent["failed"] == 0, "mail worker sends the queue", sent)  # type: ignore[index]
    left = db.execute("SELECT count(*) FROM email_outbox WHERE status = 'sent' AND body <> ''").fetchone()[0]  # type: ignore[index]
    check(left == 0, "every sent message has its body wiped (one-time links do not linger)")
    eml = list(Path(MAIL_DIR).glob("*.eml"))
    check(
        len(eml) == sent["sent"] and all(b"Auto-Submitted" in f.read_bytes() for f in eml),
        f"{len(eml)} .eml files written",
        len(eml),
    )  # type: ignore[index]
    check(run_worker("--only", "mail")["mail"]["sent"] == 0, "a second worker run sends nothing twice")  # type: ignore[index]
    one = db.execute("SELECT id, to_user_id FROM email_outbox WHERE status = 'sent' ORDER BY id LIMIT 1").fetchone()
    bounce = subprocess.run(
        [sys.executable, "-m", "app.cli", "record-bounce", "--id", str(one[0])],  # type: ignore[index]
        capture_output=True,
        check=False,
        text=True,
        env=os.environ,
        cwd=Path(__file__).resolve().parent.parent,
        timeout=60,
    )
    check(
        bounce.returncode == 0 and "recorded" in bounce.stdout,
        "bounce recorded from the CLI",
        bounce.stdout + bounce.stderr[-200:],
    )
    check(
        db.execute("SELECT email_bounced_at IS NOT NULL FROM users WHERE id = %s", (one[1],)).fetchone()[0],  # type: ignore[index]
        "the bounced address is suppressed",
    )
    jobs = adm.get("/admin/jobs")
    check(
        jobs.status_code == 200 and jobs.json()["worker"]["alive"] is True and jobs.json()["mail"]["bounced"] >= 1,
        "admin sees a live worker and the bounce",
        jobs.text[:200],
    )
    check(author.get("/admin/jobs").status_code == 403, "author cannot see worker health")

    print("7. B6: production, proofs, automatic publication, public record, DOI deposit, OAI-PMH")
    pub = {
        "doi_prefix": "10.99999",
        "issn_online": "2049-3630",
        "depositor_name": "University of Kigali",
        "depositor_email": "JETED@uok.ac.rw",
    }
    check(
        ed.req("PUT", "/admin/settings/publication", json=pub).status_code == 403,
        "an editor cannot change publication settings",
    )
    check(
        eic.req("PUT", "/admin/settings/publication", json=pub).status_code == 200,
        "EiC saves DOI prefix, ISSN and depositor",
    )
    check(state(db, ms) == "IN_PRODUCTION", "accepted manuscript is already in production (automatic, per policy)")
    up = ed.c.post(
        f"/manuscripts/{ms}/galleys",
        params={"kind": "galley_pdf", "filename": "typeset.pdf"},
        content=make_pdf(),
        headers={"x-csrf-token": ed.csrf, "content-type": "application/octet-stream"},
    )
    check(
        up.status_code == 201 and up.json()["scan"] == "clean",
        "editor uploads the typeset PDF galley (scanned)",
        up.text[:160],
    )
    check(
        author.c.post(
            f"/manuscripts/{ms}/galleys",
            params={"kind": "galley_pdf", "filename": "x.pdf"},
            content=make_pdf(),
            headers={"x-csrf-token": author.csrf, "content-type": "application/octet-stream"},
        ).status_code
        == 403,
        "an author cannot upload galleys",
    )
    gid = up.json()["id"]
    check(
        ed.post(f"/manuscripts/{ms}/production/proof").status_code == 200 and state(db, ms) == "PROOFING",
        "proofs sent to the author",
    )
    seen = author.get(f"/manuscripts/{ms}/production").json()
    check([g["id"] for g in seen["galleys"]] == [gid], "author sees exactly the proofs to approve")
    check(author.get(f"/manuscripts/{ms}/files/{gid}/download").status_code == 200, "author downloads the proofs")
    r = author.post(f"/manuscripts/{ms}/proofs/approve", json={"galley_file_id": str(uuid.uuid4())})
    check(
        r.status_code == 409 and r.json()["code"] == "stale_proofs",
        "approving a file that is not the current proofs is refused",
    )
    check(
        eic.post("/issues", json={"volume": 1, "number": 1, "year": 2027}).status_code == 201, "EiC opens Vol. 1 No. 1"
    )
    r = author.post(f"/manuscripts/{ms}/proofs/approve", json={"galley_file_id": gid})
    check(
        r.status_code == 200 and r.json()["state"] == "PUBLISHED",
        "author approves; the policy publishes it automatically",
        r.text[:160],
    )
    art = str(db.execute("SELECT id FROM articles WHERE manuscript_id = %s", (ms,)).fetchone()[0])  # type: ignore[index]
    anon = httpx.Client(base_url=BASE + "/api/v1", timeout=30)
    r = anon.get(f"/public/articles/{art}")
    check(
        r.status_code == 200 and r.json()["doi"] == "10.99999/jeted.1.1.1",
        "anonymous reader sees the article with its DOI",
        r.text[:160],
    )
    page = anon.get(f"/public/articles/{art}/html")
    needed = (
        "citation_title",
        "citation_author",
        "citation_publication_date",
        "citation_journal_title",
        "citation_pdf_url",
        "citation_doi",
        "citation_issn",
    )
    check(
        page.status_code == 200 and all(f'name="{t}"' in page.text for t in needed),
        "landing page has the Google Scholar tags",
        [t for t in needed if t not in page.text],
    )
    pdf = anon.get(f"/public/articles/{art}/galley/pdf")
    check(
        pdf.status_code == 200
        and pdf.content.startswith(b"%PDF-")
        and pdf.headers["content-type"] == "application/pdf",
        "the PDF galley is public",
    )
    bib, ris = anon.get(f"/public/articles/{art}/cite/bibtex"), anon.get(f"/public/articles/{art}/cite/ris")
    check(
        bib.status_code == 200 and "@article{" in bib.text and ris.text.startswith("TY  - JOUR"),
        "BibTeX and RIS export",
    )
    oai = anon.get("/oai", params={"verb": "ListRecords", "metadataPrefix": "oai_dc"})
    check(oai.status_code == 200 and art in oai.text and "<dc:title>" in oai.text, "OAI-PMH ListRecords lists it")
    check(
        anon.get("/oai", params={"verb": "Identify"}).text.count("<protocolVersion>2.0</protocolVersion>") == 1,
        "OAI-PMH Identify",
    )
    leaks = [emails["author"], emails["editor"], emails["rev1"], "Dr Ruth Kamau", ms]
    everything = (
        page.text
        + bib.text
        + ris.text
        + oai.text
        + anon.get(f"/public/articles/{art}").text
        + anon.get("/public/articles").text
    )
    check(
        not any(x in everything for x in leaks),
        "no e-mail address, reviewer name or manuscript id appears in any public output",
    )
    check(
        anon.get(f"/manuscripts/{ms}/production").status_code == 401
        and anon.get("/admin/doi-deposits").status_code == 401,
        "editorial endpoints stay closed to the public",
    )
    dep = db.execute("SELECT id, status, deposit_xml FROM doi_deposits WHERE article_id = %s", (art,)).fetchone()
    xml = eic.get(f"/admin/doi-deposits/{dep[0]}/xml")  # type: ignore[index]
    check(
        dep[1] == "pending" and xml.status_code == 200 and crossref.check_structure(xml.text) == [],  # type: ignore[index]
        "Crossref deposit queued and structurally checked (NOT validated against the official XSD)",
        crossref.check_structure(xml.text)[:3],
    )
    check(author.get("/admin/doi-deposits").status_code == 403, "author cannot read deposits")
    check(
        db.execute("SELECT count(*) FROM email_outbox WHERE template = 'published'").fetchone()[0] >= 1,
        "the author is told it is published",
    )  # type: ignore[index]
    check(
        eic.post(f"/issues/{db.execute('SELECT id FROM issues').fetchone()[0]}/publish").status_code == 200,
        "EiC closes the issue",
    )  # type: ignore[index]
    tl = db.execute(
        "SELECT actor_role FROM timeline_events WHERE manuscript_id = %s ORDER BY id DESC LIMIT 2", (ms,)
    ).fetchall()
    check(
        [x[0] for x in tl] == ["system", "system"],
        "the last two transitions (SCHEDULED, PUBLISHED) were made by the automation, audited",
    )

    print("8. B7a: advisory AI helpers (local), the human decision, and the external-lookup switches")
    sh = ed.req("POST", f"/manuscripts/{ms}/ai/scope-hint")
    check(
        sh.status_code == 200 and sh.json()["advisory"] is True and "enterprise" in sh.json()["hits"],
        "scope hint is advisory and names the matched terms",
        sh.text[:160],
    )
    check(author.req("POST", f"/manuscripts/{ms}/ai/scope-hint").status_code in (403, 404), "an author cannot call it")
    rc = ed.req("POST", f"/manuscripts/{ms}/ai/reference-check", json={})
    check(
        rc.status_code == 200 and rc.json()["external"] is False and rc.json()["looked_up"] == 0,
        "reference check reads the manuscript locally (no lookup)",
        rc.text[:160],
    )
    lk = ed.req("POST", f"/manuscripts/{ms}/ai/reference-check", json={"lookup": True})
    check(
        lk.status_code == 409 and lk.json()["code"] == "external_lookup_off",
        "registry lookup is refused while the deployment and journal switches are off",
    )
    check(
        eic.req("PUT", "/admin/settings/ai", json={"reference_lookup": True}).json()["external_lookup_effective"]
        is False,
        "the journal switch alone does not enable lookups (deployment switch is off)",
    )
    inv = sh.json()["invocation_id"]
    check(
        ed.req("POST", f"/ai/invocations/{inv}/decision", json={"accepted": True}).status_code == 200
        and ed.req("POST", f"/ai/invocations/{inv}/decision", json={"accepted": False}).status_code == 409,
        "the editor records the decision once",
    )
    hist = ed.req("GET", f"/manuscripts/{ms}/ai/history").json()["items"]
    check(
        {h["purpose"] for h in hist} >= {"scope_hint", "reference_check"} and not any(h["external"] for h in hist),
        "history lists every call; none was external",
    )
    check(
        db.execute("SELECT count(*) FROM ai_invocations WHERE external").fetchone()[0] == 0,
        "no external AI call was ever made or logged in this run",
    )
    try:
        db.execute("UPDATE ai_invocations SET purpose = 'x' WHERE id = %s", (inv,))
        check(False, "the log cannot be rewritten")
    except psycopg.Error:
        check(True, "the log cannot be rewritten (even by the database owner)")

    print("5. Audit trail")
    r = adm.get("/admin/audit")
    check(r.status_code == 200, "admin can read the audit log", r.text[:120])
    n_t = db.execute("SELECT count(*) FROM timeline_events WHERE manuscript_id = %s", (ms,)).fetchone()[0]  # type: ignore[index]
    n_a = db.execute(
        "SELECT count(*) FROM audit_events WHERE entity = %s AND action = 'state.transition'", (f"manuscript:{ms}",)
    ).fetchone()[0]  # type: ignore[index]
    check(n_t == n_a and n_t > 0, f"every transition has both a timeline row and an audit row ({n_t} = {n_a})")
    if export := os.environ.get(
        "JETED_SMOKE_EXPORT"
    ):  # DEV ONLY: lets the web end-to-end test sign in as the accounts made here
        import json

        art = db.execute("SELECT id::text FROM articles ORDER BY published_at DESC LIMIT 1").fetchone()
        Path(export).write_text(
            json.dumps(
                {
                    "password": PW,
                    "author": emails["author"],
                    "editor": emails["editor"],
                    "eic": emails["eic"],
                    "eic_mfa_secret": mfa_secrets["eic"],
                    "manuscript_id": ms,
                    "article_id": art[0] if art else None,
                }
            )
        )
    for who, s in (("author", author), ("editor", ed), ("eic", eic), ("admin", adm)):
        s.post("/auth/logout")
    check(author.get("/me").status_code == 401, "after logout the session is dead")

    failed = [w for ok, w in results if not ok]
    print(f"\n{len(results) - len(failed)}/{len(results)} checks passed")
    for w in failed:
        print("  FAILED:", w)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Assigned tasks: corrective actions given to a named member of staff, with a due date and a close-out.

The Editor-in-Chief and admins create, reassign and cancel tasks; the assignee (or they) marks one done. Every change is audited
(who, what kind, never the text) and the assignee and creator are told. A closed task cannot change again (the database refuses),
and an open task past its due date raises an alert (see app.alerts).
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import Connection, text

from app import audit
from app.deps import Ctx, client_ip, get_conn, get_policy_dep, require
from app.errors import Problem
from app.mailer import queue_email
from app.policy import Policy
from app.routers.production import _actor_label
from app.workflow import notify_user

router = APIRouter(tags=["tasks"])
Conn = Annotated[Connection, Depends(get_conn)]
TaskId = Annotated[uuid.UUID, "task id"]

_SELECT = (
    "SELECT t.id, t.title, t.detail, t.assignee_id, a.name AS assignee_name, t.created_by, c.name AS created_name, "
    "t.due_on, t.subject, t.status, t.created_at, t.closed_at, t.closing_note "
    "FROM tasks t JOIN users a ON a.id = t.assignee_id JOIN users c ON c.id = t.created_by "
)


def _today() -> date:
    return datetime.now(UTC).date()


def _card(r: Any) -> dict[str, Any]:
    return {
        "id": str(r.id),
        "title": r.title,
        "detail": r.detail,
        "assignee": {"id": str(r.assignee_id), "name": r.assignee_name},
        "created_by": {"id": str(r.created_by), "name": r.created_name},
        "due_on": r.due_on.isoformat() if r.due_on else None,
        "subject": r.subject,
        "status": r.status,
        "overdue": r.status == "open" and r.due_on is not None and r.due_on < _today(),
        "created_at": r.created_at,
        "closed_at": r.closed_at,
        "closing_note": r.closing_note,
    }


def _title(v: str) -> str:
    v = v.strip()
    if not 3 <= len(v) <= 200:
        raise ValueError("The title needs 3 to 200 characters.")
    return v


class TaskIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str
    detail: str = Field("", max_length=2000)
    assignee_id: uuid.UUID
    due_on: date | None = None
    subject: str | None = Field(None, max_length=40)

    _t = field_validator("title")(_title)


class TaskPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str | None = None
    detail: str | None = Field(None, max_length=2000)
    assignee_id: uuid.UUID | None = None
    due_on: date | None = None
    subject: str | None = Field(None, max_length=40)

    @field_validator("title")
    @classmethod
    def _title_ok(cls, v: str | None) -> str | None:
        return None if v is None else _title(v)


class DoneIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    note: str = Field("", max_length=1000)


class CancelIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: str = Field(min_length=3, max_length=1000)


def _check_subject(subject: str | None, policy: Policy) -> None:
    if subject and subject not in {ix["id"] for ix in policy.raw["indexing"]}:  # type: ignore[attr-defined]
        raise Problem(422, "unknown_index", f"There is no index called '{subject}'.")


def _check_due(due: date | None) -> None:
    if due is not None and due < _today():
        raise Problem(422, "due_in_past", "The due date cannot be in the past.")


def _assignee(conn: Connection, ctx: Ctx, policy: Policy, user_id: uuid.UUID) -> Any:
    roles = [r for r in policy.permissions if policy.can(r, "tasks.own") and r != "system"]
    row = conn.execute(
        text(
            "SELECT u.id, u.name, u.email::text AS email FROM users u WHERE u.id = :u AND u.status = 'active' AND EXISTS ("
            "SELECT 1 FROM journal_roles jr WHERE jr.user_id = u.id AND jr.journal_id = :j AND jr.role::text = ANY(:roles))"
        ),
        {"u": user_id, "j": ctx.journal.id, "roles": roles},
    ).first()
    if row is None:
        raise Problem(422, "not_assignable", "Tasks can only be given to active staff of this journal.")
    return row


def _tell(conn: Connection, user: Any, subject: str, body: str) -> None:
    notify_user(conn, user.id, subject)
    queue_email(conn, to_address=user.email, to_user_id=user.id, template="task", subject=subject, body=body)


def _body(title: str, detail: str, due: date | None, note: str = "") -> str:
    lines = [f"Task: {title}"] + ([detail] if detail else [])
    lines.append(f"Due: {due.strftime('%d %B %Y')}" if due else "Due: no date set")
    if note:
        lines.append(note)
    return "\n".join(lines) + "\n\nPlease sign in to the journal system and open the Tasks page."


def _load(conn: Connection, task_id: uuid.UUID, lock: bool = False) -> Any:
    row = conn.execute(text(_SELECT + "WHERE t.id = :i" + (" FOR UPDATE OF t" if lock else "")), {"i": task_id}).first()
    if row is None:
        raise Problem(404, "not_found", "There is no such task.")
    return row


def _audit(
    conn: Connection, request: Request, ctx: Ctx, action: str, task_id: uuid.UUID, detail: dict[str, Any]
) -> None:
    audit.record(
        conn,
        action=action,
        entity=f"task:{task_id}",
        actor_id=ctx.user_id,
        actor_role=_actor_label(ctx),
        journal_id=ctx.journal.id,
        detail=detail,
        ip=client_ip(request),
    )


def _is_manager(ctx: Ctx, policy: Policy) -> bool:
    return any(policy.can(r, "tasks.manage") for r in ctx.roles)


@router.post("/admin/tasks", status_code=201)
def create_task(
    request: Request,
    body: TaskIn,
    conn: Conn,
    ctx: Ctx = Depends(require("tasks.manage")),
    policy: Policy = Depends(get_policy_dep),
) -> dict[str, Any]:
    _check_subject(body.subject, policy)
    _check_due(body.due_on)
    who = _assignee(conn, ctx, policy, body.assignee_id)
    tid = conn.execute(
        text(
            "INSERT INTO tasks (journal_id, title, detail, assignee_id, created_by, due_on, subject) "
            "VALUES (:j, :t, :d, :a, :c, :o, :s) RETURNING id"
        ),
        {
            "j": ctx.journal.id,
            "t": body.title,
            "d": body.detail.strip(),
            "a": who.id,
            "c": ctx.user_id,
            "o": body.due_on,
            "s": body.subject or None,
        },
    ).scalar_one()
    _tell(conn, who, f"New task for you: {body.title}", _body(body.title, body.detail.strip(), body.due_on))
    _audit(
        conn,
        request,
        ctx,
        "task.create",
        tid,
        {"assignee": str(who.id), "subject": body.subject, "due_on": str(body.due_on)},
    )
    conn.commit()
    return _card(_load(conn, tid))


@router.get("/admin/tasks")
def list_tasks(
    conn: Conn,
    status: Literal["open", "closed", "all"] = "open",
    assignee_id: uuid.UUID | None = None,
    ctx: Ctx = Depends(require("tasks.manage")),
) -> dict[str, Any]:
    where, args = ["TRUE"], {}
    if status != "all":
        where.append("t.status = 'open'" if status == "open" else "t.status <> 'open'")
    if assignee_id:
        where.append("t.assignee_id = :a")
        args["a"] = assignee_id
    rows = conn.execute(
        text(
            _SELECT
            + f"WHERE {' AND '.join(where)} ORDER BY (t.status = 'open') DESC, t.due_on NULLS LAST, t.created_at DESC LIMIT 500"
        ),
        args,
    ).all()
    cards = [_card(r) for r in rows]
    return {
        "tasks": cards,
        "open": sum(1 for c in cards if c["status"] == "open"),
        "overdue": sum(1 for c in cards if c["overdue"]),
    }


@router.get("/tasks/mine")
def my_tasks(
    conn: Conn,
    status: Literal["open", "closed", "all"] = "open",
    ctx: Ctx = Depends(require("tasks.own")),
) -> dict[str, Any]:
    where = ["t.assignee_id = :u"]
    if status != "all":
        where.append("t.status = 'open'" if status == "open" else "t.status <> 'open'")
    rows = conn.execute(
        text(
            _SELECT
            + f"WHERE {' AND '.join(where)} ORDER BY (t.status = 'open') DESC, t.due_on NULLS LAST, t.created_at DESC LIMIT 200"
        ),
        {"u": ctx.user_id},
    ).all()
    cards = [_card(r) for r in rows]
    return {
        "tasks": cards,
        "open": sum(1 for c in cards if c["status"] == "open"),
        "overdue": sum(1 for c in cards if c["overdue"]),
    }


@router.patch("/admin/tasks/{task_id}")
def update_task(
    request: Request,
    task_id: uuid.UUID,
    body: TaskPatch,
    conn: Conn,
    ctx: Ctx = Depends(require("tasks.manage")),
    policy: Policy = Depends(get_policy_dep),
) -> dict[str, Any]:
    cur = _load(conn, task_id, lock=True)
    if cur.status != "open":
        raise Problem(409, "task_closed", "A closed task cannot be changed.")
    sets: dict[str, Any] = {}
    if body.title is not None:
        sets["title"] = body.title
    if body.detail is not None:
        sets["detail"] = body.detail.strip()
    if "due_on" in body.model_fields_set:
        _check_due(body.due_on)
        sets["due_on"] = body.due_on
    if "subject" in body.model_fields_set:
        _check_subject(body.subject, policy)
        sets["subject"] = body.subject or None
    new_assignee = None
    if body.assignee_id is not None and body.assignee_id != cur.assignee_id:
        new_assignee = _assignee(conn, ctx, policy, body.assignee_id)
        sets["assignee_id"] = new_assignee.id
    if sets:
        conn.execute(
            text("UPDATE tasks SET " + ", ".join(f"{k} = :{k}" for k in sets) + ", updated_at = now() WHERE id = :id"),
            {**sets, "id": task_id},
        )
    after = _load(conn, task_id)
    if new_assignee is not None:
        _tell(conn, new_assignee, f"Task handed to you: {after.title}", _body(after.title, after.detail, after.due_on))
    _audit(
        conn, request, ctx, "task.update", task_id, {"changed": sorted(sets), "reassigned": new_assignee is not None}
    )
    conn.commit()
    return _card(after)


@router.post("/tasks/{task_id}/complete")
def complete_task(
    request: Request,
    task_id: uuid.UUID,
    conn: Conn,
    body: DoneIn | None = None,
    ctx: Ctx = Depends(require("tasks.own")),
    policy: Policy = Depends(get_policy_dep),
) -> dict[str, Any]:
    note = body.note.strip() if body else ""
    cur = _load(conn, task_id, lock=True)
    if cur.assignee_id != ctx.user_id and not _is_manager(ctx, policy):
        raise Problem(
            403, "forbidden", "Only the person the task is assigned to, or the Editor-in-Chief, can finish it."
        )
    if cur.status != "open":
        raise Problem(409, "task_closed", "This task is already closed.")
    conn.execute(
        text(
            "UPDATE tasks SET status = 'done', closed_at = now(), closed_by = :u, closing_note = :n, updated_at = now() WHERE id = :id"
        ),
        {"u": ctx.user_id, "n": note, "id": task_id},
    )
    if cur.created_by != ctx.user_id:
        creator = conn.execute(
            text("SELECT id, email::text AS email FROM users WHERE id = :u AND status = 'active'"),
            {"u": cur.created_by},
        ).first()
        if creator:
            _tell(
                conn,
                creator,
                f"Task done: {cur.title}",
                f"{ctx.name} marked this task done.\n" + (f"Note: {note}\n" if note else ""),
            )
    _audit(conn, request, ctx, "task.complete", task_id, {"by_assignee": cur.assignee_id == ctx.user_id})
    conn.commit()
    return _card(_load(conn, task_id))


@router.post("/admin/tasks/{task_id}/cancel")
def cancel_task(
    request: Request,
    task_id: uuid.UUID,
    body: CancelIn,
    conn: Conn,
    ctx: Ctx = Depends(require("tasks.manage")),
) -> dict[str, Any]:
    cur = _load(conn, task_id, lock=True)
    if cur.status != "open":
        raise Problem(409, "task_closed", "This task is already closed.")
    conn.execute(
        text(
            "UPDATE tasks SET status = 'cancelled', closed_at = now(), closed_by = :u, closing_note = :n, updated_at = now() WHERE id = :id"
        ),
        {"u": ctx.user_id, "n": body.reason.strip(), "id": task_id},
    )
    who = conn.execute(
        text("SELECT id, email::text AS email FROM users WHERE id = :u AND status = 'active'"), {"u": cur.assignee_id}
    ).first()
    if who:
        _tell(conn, who, f"Task cancelled: {cur.title}", f"This task was cancelled.\nReason: {body.reason.strip()}\n")
    _audit(conn, request, ctx, "task.cancel", task_id, {})
    conn.commit()
    return _card(_load(conn, task_id))

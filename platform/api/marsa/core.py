"""Business rules shared by the API, the app server and the worker."""
from __future__ import annotations

import hashlib
import re
import secrets
import string
from datetime import datetime, timezone
from typing import Any

from . import audit, db
from .auth import User
from .config import get_config

_ALPHABET = string.ascii_lowercase + string.digits


def new_app_id() -> str:
    """16 random characters (about 82 bits): fixed and unguessable (FR-04)."""
    return "".join(secrets.choice(_ALPHABET) for _ in range(16))


_ID_RE = re.compile(r"^[a-z0-9]{8,40}$")


def ID_OK(app_id: str) -> bool:
    return bool(_ID_RE.match(app_id or ""))


def new_version_id() -> str:
    return "v" + secrets.token_hex(8)


def now() -> datetime:
    return datetime.now(timezone.utc)


# ---------------------------------------------------------------------- reading
def get_app(app_id: str, c=None) -> dict | None:
    q = "select * from apps where id = %s"
    row = (c.execute(q, (app_id,)).fetchone() if c else db.one(q, (app_id,)))
    if not row:
        return None
    mq = "select kind, ptype, principal from app_members where app_id = %s order by kind, ptype, principal"
    members = c.execute(mq, (app_id,)).fetchall() if c else db.all_rows(mq, (app_id,))
    row["members"] = members
    return row


def members(app: dict, kind: str) -> list[dict]:
    return [{"type": m["ptype"], "name": m["principal"]} for m in app["members"] if m["kind"] == kind]


def _matches(app: dict, kind: str, username: str, groups: list[str]) -> list[str] | None:
    """Return the matching groups ([] for a direct match) or None if no match."""
    hit_groups = []
    for m in app["members"]:
        if m["kind"] != kind:
            continue
        if m["ptype"] == "user" and m["principal"].lower() == username.lower():
            return []
        if m["ptype"] == "group" and m["principal"] in groups:
            hit_groups.append(m["principal"])
    return hit_groups or None


def is_owner(app: dict, username: str, groups: list[str]) -> bool:
    return app["owner"].lower() == username.lower() or _matches(app, "coowner", username, groups) is not None


def view_match(app: dict, username: str, groups: list[str]) -> list[str] | None:
    """Groups that let this user view ([] = direct or owner), or None."""
    if is_owner(app, username, groups):
        return []
    hit = _matches(app, "viewer", username, groups)
    if hit is not None:
        return hit
    return _matches(app, "editor", username, groups)


def can_write(app: dict, username: str, groups: list[str]) -> bool:
    if is_owner(app, username, groups):
        return True
    if view_match(app, username, groups) is None:
        return False
    return app["write_rule"] == "all" or _matches(app, "editor", username, groups) is not None


def is_expired(app: dict) -> bool:
    return bool(app.get("expires_at") and app["expires_at"] <= now())


def can_manage(app: dict, u: User) -> bool:
    return is_owner(app, u.username, u.groups)


# ---------------------------------------------------------------------- notifications
def notify(c, *, kind: str, message: str, app_id: str | None = None, username: str | None = None,
           role: str | None = None) -> None:
    c.execute("insert into notifications(username, role, app_id, kind, message) values (%s, %s, %s, %s, %s)",
              (username, role, app_id, kind, message))


def notify_owners(c, app: dict, kind: str, message: str) -> None:
    names = {app["owner"]} | {m["principal"] for m in app["members"] if m["kind"] == "coowner" and m["ptype"] == "user"}
    for n in names:
        notify(c, kind=kind, message=message, app_id=app["id"], username=n)


# ---------------------------------------------------------------------- jobs
def enqueue(c, kind: str, payload: dict[str, Any]) -> None:
    c.execute("insert into jobs(kind, payload) values (%s, %s)", (kind, db.Jsonb(payload)))
    c.execute("select pg_notify('marsa_jobs', %s)", (kind,))


def store_upload(c, app_id: str, version_id: str, number: int, filename: str, content: bytes, who: str) -> None:
    """Keep the original unchanged in quarantine and queue the scan (S1 step 4, S3 step 2)."""
    from .objects import QUARANTINE, store
    safe_name = (filename or "upload").replace("/", "_").replace("\\", "_")[-120:]
    store().put(QUARANTINE, f"{app_id}/{version_id}/{safe_name}", content)
    c.execute(
        "insert into versions(id, app_id, number, filename, size_bytes, sha256, uploaded_by) values (%s,%s,%s,%s,%s,%s,%s)",
        (version_id, app_id, number, safe_name, len(content), hashlib.sha256(content).hexdigest(), who))
    enqueue(c, "scan", {"version_id": version_id})


def set_members(c, app_id: str, kind: str, entries: list[dict], who: str) -> tuple[list, list]:
    """Replace one member list; return (added, removed) for the audit log."""
    want = set()
    for e in entries:
        t = e.get("type", "user")
        name = str(e.get("name", "")).strip()
        if t not in ("user", "group") or not name:
            continue
        want.add((t, name))
    have = {(r["ptype"], r["principal"]) for r in c.execute(
        "select ptype, principal from app_members where app_id=%s and kind=%s", (app_id, kind)).fetchall()}
    for t, n in want - have:
        c.execute("insert into app_members(app_id, kind, ptype, principal, added_by) values (%s,%s,%s,%s,%s)",
                  (app_id, kind, t, n, who))
    for t, n in have - want:
        c.execute("delete from app_members where app_id=%s and kind=%s and ptype=%s and principal=%s", (app_id, kind, t, n))
    return sorted(want - have), sorted(have - want)


def delete_app(app_id: str, who: User, reason: str) -> None:
    """FR-19: delete all versions, served copies and app data. The app row stays (status deleted) for the register."""
    from .objects import PUBLISHED, QUARANTINE, store
    store().delete_prefix(PUBLISHED, app_id)
    store().delete_prefix(QUARANTINE, app_id)
    with db.conn() as c:
        c.execute("delete from app_data where app_id=%s", (app_id,))
        c.execute("delete from tab_data where app_id=%s", (app_id,))
        c.execute("delete from versions where app_id=%s", (app_id,))
        c.execute("delete from app_members where app_id=%s", (app_id,))
        c.execute("delete from access_requests where app_id=%s", (app_id,))
        c.execute("update apps set status='deleted', status_reason=%s, live_version=null, updated_at=now() where id=%s",
                  (reason, app_id))
        audit.record(who.username, "app.delete", app_id=app_id, roles=who.roles, detail={"reason": reason}, c=c)


def app_link(app_id: str) -> str:
    return f"{get_config().apps_origin}/a/{app_id}/"

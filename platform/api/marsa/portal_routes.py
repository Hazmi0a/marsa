"""Portal API (/api/v1): one versioned contract for every client's front end (HD-05, NFR-22).

Accepts only Keycloak access tokens (Bearer JWT) issued to the portal client.
"""
from __future__ import annotations

import csv
import io
import json
import zipfile
from datetime import date, datetime, time as dtime, timezone
from importlib import resources
from typing import Literal

import httpx
from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field, field_validator

from . import audit, auth, core, db, settings
from .auth import User
from .config import get_config

router = APIRouter(prefix="/api/v1", tags=["portal"])
Me = Depends(auth.portal_user)


# ===================================================================== models
class Principal(BaseModel):
    type: Literal["user", "group"] = "user"
    name: str = Field(min_length=1, max_length=200)


class AppMeta(BaseModel):
    """Publish form (FR-03, FR-36, FR-28, FR-32)."""
    title: str = Field(min_length=1, max_length=200)
    viewers: list[Principal] = Field(min_length=1)
    editors: list[Principal] = []
    coowners: list[Principal] = []
    expires_on: date | None = None
    classification: str = Field(min_length=1, max_length=60)
    purpose: str = Field(min_length=1, max_length=1000)
    personal_data: bool
    scope: Literal["shared", "viewer"] = "shared"
    write_rule: Literal["all", "editors"] = "all"

    @field_validator("title", "purpose", "classification")
    @classmethod
    def strip(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("required")
        return v


class AppPatch(BaseModel):
    title: str | None = Field(None, min_length=1, max_length=200)
    viewers: list[Principal] | None = None
    editors: list[Principal] | None = None
    coowners: list[Principal] | None = None
    expires_on: date | None = None
    clear_expiry: bool = False
    classification: str | None = None
    purpose: str | None = None
    personal_data: bool | None = None
    write_rule: Literal["all", "editors"] | None = None


class Decision(BaseModel):
    decision: Literal["approve", "reject"]
    reason: str = Field(min_length=1, max_length=2000)


class AccessDecision(BaseModel):
    decision: Literal["grant", "refuse"]


class Reason(BaseModel):
    reason: str = Field(min_length=1, max_length=1000)


class Person(BaseModel):
    person: str = Field(min_length=1, max_length=200)


# ===================================================================== helpers
def _source(request: Request) -> str:
    return (request.headers.get("x-forwarded-for") or (request.client.host if request.client else "")).split(",")[0].strip()


def _need(cond: bool, msg: str = "Not allowed") -> None:
    if not cond:
        raise HTTPException(403, msg)


def _app_or_404(app_id: str) -> dict:
    app = core.get_app(app_id) if core.ID_OK(app_id) else None
    if not app or app["status"] == "deleted":
        raise HTTPException(404, "App not found")
    return app


def _managed(app_id: str, u: User, admin_ok: bool = False) -> dict:
    app = _app_or_404(app_id)
    _need(core.can_manage(app, u) or (admin_ok and u.is_admin), "Only the app's owners can do this")
    return app


def _expiry(d: date | None) -> datetime | None:
    # The app stops opening at the end of the chosen day (Riyadh time, UTC+3).
    if d is None:
        return None
    return datetime.combine(d, dtime(20, 59, 59), tzinfo=timezone.utc)


def _version_out(v: dict | None) -> dict | None:
    if not v:
        return None
    return {"id": v["id"], "number": v["number"], "state": v["state"], "filename": v["filename"],
            "size_bytes": v["size_bytes"], "uploaded_by": v["uploaded_by"], "uploaded_at": v["uploaded_at"],
            "published_at": v.get("published_at"), "summary": v.get("summary") or {},
            "decided_by": v.get("decided_by"), "decided_at": v.get("decided_at"), "decision_reason": v.get("decision_reason")}


def app_out(app: dict, u: User, extra: bool = True) -> dict:
    out = {
        "id": app["id"], "title": app["title"], "owner": app["owner"], "link": core.app_link(app["id"]),
        "status": app["status"], "status_reason": app["status_reason"],
        "expires_at": app["expires_at"], "expired": core.is_expired(app), "scope": app["scope"],
        "write_rule": app["write_rule"], "classification": app["classification"], "purpose": app["purpose"],
        "personal_data": app["personal_data"], "created_at": app["created_at"], "updated_at": app["updated_at"],
        "viewers": core.members(app, "viewer"), "editors": core.members(app, "editor"),
        "coowners": core.members(app, "coowner"),
        "can_manage": core.can_manage(app, u),
    }
    if extra:
        # Read live and latest in one snapshot: the worker may publish between two separate reads,
        # which showed a published latest version while live was still empty.
        with db.conn() as c:
            c.execute("set transaction isolation level repeatable read")
            cur = c.execute("select live_version from apps where id=%s", (app["id"],)).fetchone()
            live_id = cur["live_version"] if cur else None
            live = c.execute("select * from versions where id=%s", (live_id,)).fetchone() if live_id else None
            latest = c.execute("select * from versions where app_id=%s order by number desc limit 1",
                               (app["id"],)).fetchone()
        out["live_version"] = _version_out(live)
        out["latest_version"] = _version_out(latest)
        out["open_requests"] = db.one("select count(*) n from access_requests where app_id=%s and state='open'",
                                      (app["id"],))["n"]
    return out


async def _read_upload(file: UploadFile) -> bytes:
    limit = int(settings.get("upload_limit_mb")) * 1024 * 1024
    data = await file.read(limit + 1)
    if len(data) > limit:
        raise HTTPException(413, f"The upload is larger than the {settings.get('upload_limit_mb')} MB limit")
    if not data:
        raise HTTPException(400, "The file is empty")
    name = (file.filename or "").lower()
    if not name.endswith((".html", ".htm", ".zip")):
        raise HTTPException(400, "Upload one .html file or one .zip")
    return data


# ===================================================================== me
@router.get("/me")
def me(request: Request, u: User = Me):
    cfg = get_config()
    flags = db.one("select rules_acked from user_flags where username=%s", (u.username,))
    s = settings.all_settings()
    return {
        **u.public(),
        "is_admin": u.is_admin, "is_auditor": u.is_auditor, "is_data_owner": u.is_data_owner,
        "is_power_user": u.has(cfg.role_power_user), "can_publish": getattr(request.state, "can_publish", True),
        "rules_acked": bool(flags and flags["rules_acked"]),
        "limits": {"upload_limit_mb": s["upload_limit_mb"], "classifications": s["classifications"]},
        "apps_origin": cfg.apps_origin,
    }


@router.post("/me/rules-ack")
def rules_ack(u: User = Me):
    """FR-26: the owner confirms they read the platform rules (once)."""
    db.execute("insert into user_flags(username, rules_acked) values (%s, now()) "
               "on conflict (username) do update set rules_acked = now()", (u.username,))
    audit.record(u.username, "rules.ack", roles=u.roles)
    return {"ok": True}


# ===================================================================== apps
@router.get("/apps")
def list_apps(u: User = Me, view: Literal["mine", "shared"] = "mine"):
    """My apps (owner or co-owner), or apps shared with me."""
    rows = db.all_rows("select id from apps where status <> 'deleted' order by updated_at desc")
    out = []
    for r in rows:
        a = core.get_app(r["id"])
        if view == "mine" and core.is_owner(a, u.username, u.groups):
            out.append(app_out(a, u))
        elif view == "shared" and not core.is_owner(a, u.username, u.groups) \
                and core.view_match(a, u.username, u.groups) is not None:
            out.append(app_out(a, u, extra=False))
    return out


@router.post("/apps", status_code=201)
async def create_app(request: Request, file: UploadFile = File(...), meta: str = Form(...), u: User = Me):
    """S1: upload .html or .zip with title, viewers and privacy fields; returns the fixed link at once."""
    _need(getattr(request.state, "can_publish", True), "Your account cannot publish apps")
    try:
        m = AppMeta.model_validate_json(meta)
    except Exception as e:
        raise HTTPException(422, f"Publish form incomplete: {e}")
    if m.classification not in settings.get("classifications"):
        raise HTTPException(422, "Unknown data classification")
    content = await _read_upload(file)
    app_id, vid = core.new_app_id(), core.new_version_id()
    with db.conn() as c:
        c.execute("insert into apps(id, title, owner, expires_at, scope, write_rule, classification, purpose, personal_data) "
                  "values (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                  (app_id, m.title, u.username, _expiry(m.expires_on), m.scope, m.write_rule, m.classification,
                   m.purpose, m.personal_data))
        for kind, lst in (("viewer", m.viewers), ("editor", m.editors), ("coowner", m.coowners)):
            core.set_members(c, app_id, kind, [p.model_dump() for p in lst], u.username)
        core.store_upload(c, app_id, vid, 1, file.filename or "index.html", content, u.username)
        audit.record(u.username, "app.create", app_id=app_id, version_id=vid, roles=u.roles, source=_source(request),
                     detail={"title": m.title, "classification": m.classification, "personal_data": m.personal_data,
                             "scope": m.scope, "write_rule": m.write_rule, "size": len(content)}, c=c)
    return app_out(core.get_app(app_id), u)


@router.get("/apps/{app_id}")
def get_app(app_id: str, u: User = Me):
    app = _app_or_404(app_id)
    _need(core.can_manage(app, u) or u.is_admin or u.is_auditor
          or core.view_match(app, u.username, u.groups) is not None)
    return app_out(app, u)


@router.patch("/apps/{app_id}")
def patch_app(app_id: str, p: AppPatch, request: Request, u: User = Me):
    """Change title, viewers, editors, co-owners, expiry or privacy fields; no re-upload (FR-12)."""
    app = _managed(app_id, u)
    changes: dict = {}
    with db.conn() as c:
        sets, args = [], []
        for field in ("title", "classification", "purpose", "personal_data", "write_rule"):
            v = getattr(p, field)
            if v is not None and v != app[field]:
                if field == "classification" and v not in settings.get("classifications"):
                    raise HTTPException(422, "Unknown data classification")
                sets.append(f"{field}=%s")
                args.append(v)
                changes[field] = v
        if p.clear_expiry or p.expires_on:
            new = None if p.clear_expiry else _expiry(p.expires_on)
            sets.append("expires_at=%s")
            args.append(new)
            changes["expires_at"] = new.isoformat() if new else None
        if sets:
            c.execute(f"update apps set {', '.join(sets)}, updated_at=now() where id=%s", (*args, app_id))
        for kind, lst in (("viewer", p.viewers), ("editor", p.editors), ("coowner", p.coowners)):
            if lst is None:
                continue
            if kind == "viewer" and not lst:
                raise HTTPException(422, "The viewer list cannot be empty")
            added, removed = core.set_members(c, app_id, kind, [x.model_dump() for x in lst], u.username)
            if added or removed:
                changes[kind + "s"] = {"added": added, "removed": removed}
                audit.record(u.username, "access.change", app_id=app_id, roles=u.roles, source=_source(request),
                             detail={"list": kind, "added": added, "removed": removed}, c=c)
        if changes:
            audit.record(u.username, "app.update", app_id=app_id, roles=u.roles, source=_source(request),
                         detail={k: v for k, v in changes.items() if not k.endswith("s") or k == "expires_at"}, c=c)
    return app_out(core.get_app(app_id), u)


@router.delete("/apps/{app_id}")
def delete_app(app_id: str, u: User = Me, reason: str = Query("Deleted on request")):
    """FR-19: owner or admin deletes the app, all versions and its data."""
    app = _managed(app_id, u, admin_ok=True)
    core.delete_app(app["id"], u, reason)
    return {"ok": True}


# ----------------------------------------------------------------- versions (S3)
@router.post("/apps/{app_id}/versions", status_code=201)
async def upload_version(app_id: str, request: Request, file: UploadFile = File(...), u: User = Me):
    """S3: a new version under the same link, after the same scan. The live version stays until it is published."""
    app = _managed(app_id, u)
    content = await _read_upload(file)
    vid = core.new_version_id()
    with db.conn() as c:
        c.execute("select id from apps where id=%s for update", (app_id,))
        n = c.execute("select coalesce(max(number), 0) + 1 n from versions where app_id=%s", (app_id,)).fetchone()["n"]
        core.store_upload(c, app_id, vid, n, file.filename or "index.html", content, u.username)
        audit.record(u.username, "version.upload", app_id=app_id, version_id=vid, roles=u.roles,
                     source=_source(request), detail={"number": n, "size": len(content)}, c=c)
    return _version_out(db.one("select * from versions where id=%s", (vid,)))


@router.get("/apps/{app_id}/versions")
def list_versions(app_id: str, u: User = Me):
    app = _app_or_404(app_id)
    _need(core.can_manage(app, u) or u.is_admin or u.is_auditor)
    rows = db.all_rows("select * from versions where app_id=%s order by number desc", (app_id,))
    return [{**_version_out(v), "live": v["id"] == app["live_version"]} for v in rows]


@router.get("/apps/{app_id}/versions/{version_id}")
def get_version(app_id: str, version_id: str, u: User = Me):
    app = _app_or_404(app_id)
    _need(core.can_manage(app, u) or u.is_admin or u.is_auditor or u.is_data_owner)
    v = db.one("select * from versions where id=%s and app_id=%s", (version_id, app_id))
    if not v:
        raise HTTPException(404, "Version not found")
    return {**_version_out(v), "findings": v["findings"], "live": v["id"] == app["live_version"]}


@router.post("/apps/{app_id}/versions/{version_id}/rollback")
def rollback(app_id: str, version_id: str, request: Request, u: User = Me):
    """FR-17: one step back to any published version; app data is untouched (FR-29)."""
    app = _managed(app_id, u)
    v = db.one("select * from versions where id=%s and app_id=%s", (version_id, app_id))
    if not v or v["state"] != "published":
        raise HTTPException(409, "Only a published version can be made live")
    with db.conn() as c:
        c.execute("update apps set live_version=%s, updated_at=now() where id=%s", (version_id, app_id))
        audit.record(u.username, "version.rollback", app_id=app_id, version_id=version_id, roles=u.roles,
                     source=_source(request), detail={"from": app["live_version"], "to_number": v["number"]}, c=c)
    return app_out(core.get_app(app_id), u)


# ----------------------------------------------------------------- app data (FR-30, FR-33)
@router.get("/apps/{app_id}/data/export")
def export_data(app_id: str, u: User = Me):
    app = _managed(app_id, u)
    rows = db.all_rows("select scope, key, value from app_data where app_id=%s order by scope, key", (app_id,))
    audit.record(u.username, "data.export", app_id=app_id, roles=u.roles, detail={"rows": len(rows)})
    if app["scope"] == "shared":
        body = json.dumps({r["key"]: r["value"] for r in rows}, ensure_ascii=False, indent=2)
        return Response(body, media_type="application/json",
                        headers={"Content-Disposition": f'attachment; filename="{app_id}-data.json"'})
    per: dict[str, dict] = {}
    for r in rows:
        per.setdefault(r["scope"], {})[r["key"]] = r["value"]
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for viewer, data in per.items():
            z.writestr(f"{viewer}.json", json.dumps(data, ensure_ascii=False, indent=2))
    return Response(buf.getvalue(), media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="{app_id}-data-per-viewer.zip"'})


@router.post("/apps/{app_id}/data/import")
async def import_data(app_id: str, request: Request, u: User = Me):
    """FR-30: seed the shared store from a JSON object of key -> value."""
    app = _managed(app_id, u)
    if app["scope"] != "shared":
        raise HTTPException(409, "Seeding is for shared-store apps")
    try:
        data = json.loads(await request.body())
        assert isinstance(data, dict)
    except Exception:
        raise HTTPException(400, "Send one JSON object of key -> value")
    with db.conn() as c:
        for k, v in data.items():
            c.execute("insert into app_data(app_id, scope, key, value, changed_by) values (%s,'',%s,%s,%s) "
                      "on conflict (app_id, scope, key) do update set value=excluded.value, changed_by=excluded.changed_by, "
                      "changed_at=now()", (app_id, str(k), db.Jsonb(v), u.username))
        audit.record(u.username, "data.import", app_id=app_id, roles=u.roles, detail={"keys": len(data)}, c=c)
    return {"ok": True, "keys": len(data)}


# ----------------------------------------------------------------- access requests (FR-13)
@router.get("/apps/{app_id}/access-requests")
def access_requests(app_id: str, u: User = Me):
    _managed(app_id, u)
    return db.all_rows("select username, requested_at, state, decided_by, decided_at from access_requests "
                       "where app_id=%s order by requested_at desc", (app_id,))


@router.post("/apps/{app_id}/access-requests/{username}")
def decide_access(app_id: str, username: str, d: AccessDecision, request: Request, u: User = Me):
    app = _managed(app_id, u)
    with db.conn() as c:
        r = c.execute("update access_requests set state=%s, decided_by=%s, decided_at=now() "
                      "where app_id=%s and username=%s and state='open'",
                      ("granted" if d.decision == "grant" else "refused", u.username, app_id, username))
        if not r.rowcount:
            raise HTTPException(404, "No open request from this person")
        if d.decision == "grant":
            c.execute("insert into app_members(app_id, kind, ptype, principal, added_by) values (%s,'viewer','user',%s,%s) "
                      "on conflict do nothing", (app_id, username, u.username))
            audit.record(u.username, "access.change", app_id=app_id, roles=u.roles, source=_source(request),
                         detail={"list": "viewer", "added": [["user", username]], "removed": [], "via": "request"}, c=c)
        core.notify(c, kind="access_" + d.decision, username=username, app_id=app_id,
                    message=f"Your request to open '{app['title']}' was {'granted' if d.decision == 'grant' else 'refused'}")
        audit.record(u.username, "access.request_decision", app_id=app_id, roles=u.roles,
                     detail={"person": username, "decision": d.decision}, c=c)
    return {"ok": True}


# ----------------------------------------------------------------- takedown (FR-20)
@router.post("/apps/{app_id}/takedown")
def takedown(app_id: str, r: Reason, request: Request, u: User = Me):
    _need(u.is_admin, "Platform admins only")
    app = _app_or_404(app_id)
    with db.conn() as c:
        c.execute("update apps set status='takendown', status_reason=%s, updated_at=now() where id=%s", (r.reason, app_id))
        core.notify_owners(c, app, "takedown", f"'{app['title']}' was taken down: {r.reason}")
        audit.record(u.username, "app.takedown", app_id=app_id, roles=u.roles, source=_source(request),
                     detail={"reason": r.reason}, c=c)
    return {"ok": True}


@router.post("/apps/{app_id}/restore")
def restore(app_id: str, r: Reason, request: Request, u: User = Me):
    _need(u.is_admin, "Platform admins only")
    _app_or_404(app_id)
    with db.conn() as c:
        c.execute("update apps set status='active', status_reason=null, updated_at=now() where id=%s", (app_id,))
        audit.record(u.username, "app.restore", app_id=app_id, roles=u.roles, source=_source(request),
                     detail={"reason": r.reason}, c=c)
    return {"ok": True}


# ===================================================================== reviews (FR-09, FR-10)
@router.get("/reviews")
def reviews(u: User = Me, state: Literal["pending", "decided"] = "pending"):
    _need(u.is_data_owner or u.is_admin, "Data owners only")
    q = "v.state='pending_review'" if state == "pending" else "v.decided_at is not null"
    rows = db.all_rows(f"select v.*, a.title, a.owner, a.classification, a.purpose, a.personal_data from versions v "
                       f"join apps a on a.id=v.app_id where {q} and a.status <> 'deleted' order by v.uploaded_at desc limit 200")
    return [{**_version_out(v), "app_id": v["app_id"], "title": v["title"], "owner": v["owner"],
             "classification": v["classification"], "purpose": v["purpose"], "personal_data": v["personal_data"],
             "findings": v["findings"]} for v in rows]


@router.post("/reviews/{version_id}")
def decide_review(version_id: str, d: Decision, request: Request, u: User = Me):
    _need(u.is_data_owner or u.is_admin, "Data owners only")
    with db.conn() as c:
        v = c.execute("select * from versions where id=%s for update", (version_id,)).fetchone()
        if not v or v["state"] != "pending_review":
            raise HTTPException(409, "This version is not waiting for a review")
        new = "approved" if d.decision == "approve" else "rejected"
        c.execute("update versions set state=%s, decided_by=%s, decided_at=now(), decision_reason=%s where id=%s",
                  (new, u.username, d.reason, version_id))
        app = core.get_app(v["app_id"], c)
        if new == "approved":
            core.enqueue(c, "publish", {"version_id": version_id})
        core.notify_owners(c, app, "review_" + new,
                           f"Version {v['number']} of '{app['title']}' was {new} by {u.username}: {d.reason}")
        audit.record(u.username, "version.review", app_id=v["app_id"], version_id=version_id, roles=u.roles,
                     result=new, source=_source(request), detail={"reason": d.reason}, c=c)
    return {"ok": True, "state": new}


# ===================================================================== notifications
@router.get("/notifications")
def notifications(u: User = Me):
    return db.all_rows("select id, app_id, kind, message, created_at, read_at from notifications "
                       "where username=%s or role = any(%s) order by id desc limit 100", (u.username, u.roles))


@router.post("/notifications/read")
def notifications_read(u: User = Me):
    db.execute("update notifications set read_at=now() where read_at is null and (username=%s or role = any(%s))",
               (u.username, u.roles))
    return {"ok": True}


# ===================================================================== admin
def _admin(u: User) -> None:
    _need(u.is_admin, "Platform admins only")


@router.get("/admin/settings")
def get_settings(u: User = Me):
    _need(u.is_admin or u.is_auditor)
    return settings.all_settings(fresh=True)


@router.put("/admin/settings")
def put_settings(changes: dict, request: Request, u: User = Me):
    """Allowlist (FR-34), upload limit, ticket limits, quota, review categories, notice text, retention."""
    _admin(u)
    try:
        before = settings.all_settings(fresh=True)
        after = settings.update(changes, u.username)
    except KeyError as e:
        raise HTTPException(422, f"Unknown setting: {e}")
    if "notice_en" in changes or "notice_ar" in changes:
        if "notice_version" not in changes:
            after = settings.update({"notice_version": int(before["notice_version"]) + 1}, u.username)
    audit.record(u.username, "settings.change", roles=u.roles, source=_source(request),
                 detail={k: {"from": before.get(k), "to": after.get(k)} for k in changes})
    return after


def _register_rows(status: str | None, no_expiry: bool) -> list[dict]:
    q, args = "select * from apps where true", []
    if status:
        q += " and status=%s"
        args.append(status)
    if no_expiry:
        q += " and expires_at is null and status <> 'deleted'"
    rows = db.all_rows(q + " order by created_at desc", args)
    out = []
    for a in rows:
        a = core.get_app(a["id"])
        out.append({"id": a["id"], "title": a["title"], "owner": a["owner"], "status": a["status"],
                    "expires_at": a["expires_at"], "classification": a["classification"], "purpose": a["purpose"],
                    "personal_data": a["personal_data"], "scope": a["scope"],
                    "viewers": "; ".join(f"{m['type']}:{m['name']}" for m in core.members(a, "viewer")),
                    "live_version": a["live_version"], "created_at": a["created_at"], "link": core.app_link(a["id"])})
    return out


def _csv(rows: list[dict], name: str) -> Response:
    buf = io.StringIO()
    if rows:
        w = csv.DictWriter(buf, fieldnames=list(rows[0].keys()))
        w.writeheader()
        for r in rows:
            w.writerow({k: (json.dumps(v, ensure_ascii=False, default=str) if isinstance(v, (dict, list)) else v)
                        for k, v in r.items()})
    return Response("﻿" + buf.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.get("/admin/register")
def register(u: User = Me, status: str | None = None, no_expiry: bool = False, format: Literal["json", "csv"] = "json"):
    """FR-23 app register; FR-38 filter for apps with no expiry date, exportable."""
    _need(u.is_admin or u.is_auditor)
    rows = _register_rows(status, no_expiry)
    if format == "csv":
        audit.record(u.username, "register.export", roles=u.roles, detail={"no_expiry": no_expiry, "rows": len(rows)})
        return _csv(rows, "app-register.csv")
    return rows


@router.post("/admin/register/review")
def record_review(r: Reason, u: User = Me):
    """FR-38: record that the periodic review of apps with no expiry date was done."""
    _admin(u)
    n = len(_register_rows(None, True))
    audit.record(u.username, "register.no_expiry_review", roles=u.roles, detail={"note": r.reason, "apps": n})
    return {"ok": True, "apps": n}


@router.get("/audit")
def audit_log(u: User = Me, start: date | None = Query(None, alias="from"), end: date | None = Query(None, alias="to"),
              app: str | None = None, user: str | None = None, action: str | None = None,
              format: Literal["json", "csv"] = "json", limit: int = Query(500, le=50000)):
    """FR-22: auditors and admins search and export the audit log."""
    _need(u.is_admin or u.is_auditor, "Auditors and platform admins only")
    q, args = "select * from audit_log where true", []
    if start:
        q += " and at >= %s"
        args.append(start)
    if end:
        q += " and at < %s::date + 1"
        args.append(end)
    if app:
        q += " and app_id=%s"
        args.append(app)
    if user:
        q += " and actor=%s"
        args.append(user)
    if action:
        q += " and action like %s"
        args.append(action.replace("*", "%"))
    rows = db.all_rows(q + " order by id desc limit %s", (*args, limit))
    if format == "csv":
        audit.record(u.username, "audit.export", roles=u.roles,
                     detail={"from": str(start), "to": str(end), "app": app, "user": user, "rows": len(rows)})
        return _csv(rows, "audit-log.csv")
    return rows


@router.get("/admin/dsr")
def dsr_search(person: str, u: User = Me):
    """FR-39: manual data-subject request procedure: find what the platform holds about a person."""
    _admin(u)
    owned = db.all_rows("select id, title, status from apps where lower(owner)=lower(%s)", (person,))
    listed = db.all_rows("select distinct a.id, a.title, m.kind from app_members m join apps a on a.id=m.app_id "
                         "where m.ptype='user' and lower(m.principal)=lower(%s)", (person,))
    data_rows = db.all_rows("select app_id, scope, key, changed_at from app_data "
                            "where lower(scope)=lower(%s) or lower(changed_by)=lower(%s) order by app_id, key", (person, person))
    audit_n = db.one("select count(*) n from audit_log where lower(actor)=lower(%s)", (person,))["n"]
    audit.record(u.username, "dsr.search", roles=u.roles, detail={"person": person})
    return {"person": person, "apps_owned": owned, "listed_on": listed, "app_data": data_rows, "audit_entries": audit_n,
            "note": "Personal data inside uploaded app files is not indexed here; check the apps listed and their scan findings."}


@router.post("/admin/dsr/delete")
def dsr_delete(p: Person, request: Request, u: User = Me):
    """FR-39: delete a person's private app data and tab data, and remove them from viewer lists.
    Audit entries are kept (append-only) and can be exported with /audit?user=<person>&format=csv."""
    _admin(u)
    with db.conn() as c:
        d1 = c.execute("delete from app_data where lower(scope)=lower(%s)", (p.person,)).rowcount
        d2 = c.execute("delete from tab_data where lower(username)=lower(%s)", (p.person,)).rowcount
        d3 = c.execute("delete from app_members where ptype='user' and lower(principal)=lower(%s)", (p.person,)).rowcount
        d4 = c.execute("delete from access_requests where lower(username)=lower(%s)", (p.person,)).rowcount
        audit.record(u.username, "dsr.delete", roles=u.roles, source=_source(request),
                     detail={"person": p.person, "app_data": d1, "tab_data": d2, "memberships": d3, "requests": d4}, c=c)
    return {"ok": True, "app_data": d1, "tab_data": d2, "memberships": d3, "requests": d4}


# ===================================================================== directory + gallery
@router.get("/directory")
def directory(q: str = Query(min_length=2), u: User = Me):
    """People and groups for viewer lists, from Keycloak (brokered from the client's directory)."""
    cfg = get_config()
    if not cfg.apps_client_secret:
        return []
    base = cfg.oidc_server_base
    try:
        tok = httpx.post(base + "/protocol/openid-connect/token", timeout=5, data={
            "grant_type": "client_credentials", "client_id": cfg.apps_client, "client_secret": cfg.apps_client_secret,
        }).json()["access_token"]
        admin = base.replace("/realms/", "/admin/realms/")
        h = {"Authorization": f"Bearer {tok}"}
        users = httpx.get(admin + "/users", params={"search": q, "max": 10, "briefRepresentation": "true"},
                          headers=h, timeout=5).json()
        groups = httpx.get(admin + "/groups", params={"search": q, "max": 10, "briefRepresentation": "true"},
                           headers=h, timeout=5).json()
    except Exception:
        return []
    out = [{"type": "user", "name": x["username"],
            "label": " ".join(filter(None, [x.get("firstName"), x.get("lastName")])) or x["username"]} for x in users]
    out += [{"type": "group", "name": g["name"], "label": g["name"]} for g in groups]
    return out


@router.get("/gallery")
def gallery(u: User = Me):
    """FR-24: prompt gallery starter set (T1 to T4)."""
    items = []
    for f in sorted(resources.files("marsa.gallery").iterdir(), key=lambda p: p.name):
        if not f.name.endswith(".md"):
            continue
        text = f.read_text()
        head, _, body = text.partition("\n---\n")
        meta = dict(line.split(": ", 1) for line in head.strip("-\n").splitlines() if ": " in line)
        items.append({"id": meta.get("id"), "title": meta.get("title"), "output": meta.get("output"),
                      "version": meta.get("version"), "summary": meta.get("summary"), "prompt": body.strip()})
    return items

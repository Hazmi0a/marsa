"""Apps domain (HD-01, HD-02, HD-03, HD-04): open an app (S2), access tickets, storage script and store API.

Every response that carries app content is served under the enforced sandbox
header (no allow-same-origin), so each app has an opaque origin. Its requests
carry no cookies: the access ticket in the URL path is the only credential.
"""
from __future__ import annotations

import html
import json
import time
from importlib import resources
from urllib.parse import quote

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response

from . import audit, auth, core, db, settings, tickets
from .config import get_config

router = APIRouter()
STORAGE_JS = resources.files("marsa.static").joinpath("storage.js").read_text()

SANDBOX = ("sandbox allow-scripts allow-forms allow-downloads allow-modals "
           "allow-top-navigation-to-custom-protocols")
CORS = {"Access-Control-Allow-Origin": "*", "Access-Control-Expose-Headers": "X-Marsa-Ticket",
        "Access-Control-Allow-Methods": "GET, POST", "Access-Control-Allow-Headers": "Content-Type",
        "Access-Control-Max-Age": "600", "Cache-Control": "no-store", "Referrer-Policy": "no-referrer",
        "X-Content-Type-Options": "nosniff"}
PAGE_HEADERS = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer", "X-Content-Type-Options": "nosniff",
                "X-Frame-Options": "DENY",
                "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; "
                                           "frame-ancestors 'none'; base-uri 'none'"}


def _limits() -> tuple[int, int]:
    s = settings.all_settings()
    return int(s["ticket_idle_minutes"]) * 60, int(s["ticket_max_hours"]) * 3600


def csp_for(app_id: str) -> str:
    """App CSP (HD-16, HD-17): inline allowed, own path + allowlisted hosts, no unsafe-eval, sandbox enforced."""
    cfg = get_config()
    me = f"{cfg.apps_origin}/a/{app_id}/"
    allow = " ".join(settings.get("allowlist"))
    return "; ".join([
        SANDBOX,
        "default-src 'none'",
        f"script-src {me} 'unsafe-inline' {allow}".strip(),
        f"style-src {me} 'unsafe-inline' {allow}".strip(),
        f"img-src {me} data: blob: {allow}".strip(),
        f"font-src {me} data: blob: {allow}".strip(),
        f"media-src {me} data: blob:",
        f"connect-src {me} {allow}".strip(),
        f"form-action {me}",
        "frame-src 'none'",
        "worker-src blob:",
        "base-uri 'none'",
        "frame-ancestors 'none'",
    ])


# --------------------------------------------------------------------- pages
def page(title: str, body: str, status: int = 200) -> HTMLResponse:
    doc = f"""<!DOCTYPE html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>{html.escape(title)}</title>
<style>body{{font-family:system-ui,-apple-system,"Segoe UI",sans-serif;margin:0;background:#f5f6f8;color:#1d2433}}
main{{max-width:40rem;margin:4rem auto;background:#fff;border:1px solid #dde1e7;border-radius:8px;padding:2rem}}
h1{{font-size:1.4rem;margin-top:0}} button{{font:inherit;padding:.55rem 1.1rem;border-radius:6px;border:1px solid #1f5fbf;
background:#1f5fbf;color:#fff;cursor:pointer}} .muted{{color:#5b6576}} .ar{{direction:rtl;text-align:right}}
.tag{{display:inline-block;padding:.1rem .5rem;border-radius:4px;background:#eef2f8;border:1px solid #cfd8e6}}</style>
<main>{body}</main></html>"""
    return HTMLResponse(doc, status, headers=PAGE_HEADERS)


def _owner_line(app: dict) -> str:
    return f"<p class='muted'>Owner: {html.escape(app['owner'])}</p>"


def same_origin_post(request: Request) -> None:
    """Forms on the apps domain: refuse cross-site posts. Pages here use no-referrer, so browsers may send
    Origin: null; Sec-Fetch-Site tells same-origin posts apart."""
    site = request.headers.get("sec-fetch-site")
    origin = request.headers.get("origin")
    if site == "same-origin" or (site is None and origin in (None, get_config().apps_origin)):
        return
    raise HTTPException(403, "cross-site request refused")


# --------------------------------------------------------------------- sign-in
@router.get("/_sso/login")
def sso_login(next: str = "/"):
    nxt = next if next.startswith("/a/") and "//" not in next and "\\" not in next else "/"
    url, state = auth.apps_login_redirect(nxt)
    r = RedirectResponse(url, 302)
    r.set_cookie(auth.STATE_COOKIE, state, max_age=600, httponly=True, samesite="lax", path="/_sso/",
                 secure=get_config().secure_cookies)
    return r


@router.get("/_sso/callback")
def sso_callback(request: Request, code: str = "", state: str = "", error: str = ""):
    if error:
        return page("Sign-in failed", "<h1>Sign-in failed</h1><p>Please open the app link again.</p>", 400)
    user, nxt = auth.apps_login_finish(code, state, request.cookies.get(auth.STATE_COOKIE, ""))
    _, max_s = _limits()
    r = RedirectResponse(nxt, 302)
    # Host-only (no Domain attribute), HttpOnly, Lax: never leaves the apps domain (03 Identity and access).
    r.set_cookie(auth.APPS_COOKIE, auth.apps_session_cookie(user, max_s), max_age=max_s, httponly=True,
                 samesite="lax", path="/", secure=get_config().secure_cookies)
    r.delete_cookie(auth.STATE_COOKIE, path="/_sso/")
    audit.record(user.username, "apps.sign_in", roles=user.roles, source=_ip(request))
    return r


def _ip(request: Request) -> str:
    return (request.headers.get("x-forwarded-for") or (request.client.host if request.client else "")).split(",")[0].strip()


# --------------------------------------------------------------------- open (S2)
@router.get("/a/{app_id}")
@router.get("/a/{app_id}/")
def open_app(app_id: str, request: Request, next: str = ""):
    from_ticket = request.query_params.get("from", "")
    app = core.get_app(app_id) if core.ID_OK(app_id) else None
    if not app or app["status"] == "deleted":
        return page("Not found", "<h1>App not found</h1><p>This link does not lead to an app. It may have been deleted.</p>", 404)
    user = auth.apps_user(request)
    if not user:
        here = f"/a/{app_id}/" + (f"?next={quote(next)}" if next else "")
        if from_ticket:
            here += ("&" if "?" in here else "?") + f"from={quote(from_ticket)}"
        return RedirectResponse(f"/_sso/login?next={quote(here)}", 302)
    ip = _ip(request)
    if app["status"] == "takendown":
        audit.record(user.username, "app.open", app_id=app_id, result="refused_takendown", roles=user.roles, source=ip)
        return page("Not available", f"<h1>{html.escape(app['title'])}</h1><p>This app has been taken down by a "
                    f"platform admin.</p>{_owner_line(app)}", 410)
    if core.is_expired(app):
        audit.record(user.username, "app.open", app_id=app_id, result="refused_expired", roles=user.roles, source=ip)
        return page("Expired", f"<h1>{html.escape(app['title'])}</h1><p>This app expired on "
                    f"{app['expires_at']:%d %B %Y}. Ask the owner to extend it.</p>{_owner_line(app)}", 410)
    groups = core.view_match(app, user.username, user.groups)
    if groups is None:
        audit.record(user.username, "app.open", app_id=app_id, result="refused_not_listed", roles=user.roles, source=ip)
        req = db.one("select state from access_requests where app_id=%s and username=%s", (app_id, user.username))
        if req and req["state"] == "open":
            action = "<p><span class='tag'>Access requested</span> The owner has been told.</p>"
        else:
            action = (f"<form method='post' action='/a/{app_id}/request-access'>"
                      f"<button>Request access</button></form>")
        return page("No access", f"<h1>{html.escape(app['title'])}</h1><p>You are not on this app's viewer list.</p>"
                    f"{action}{_owner_line(app)}", 403)
    if not app["live_version"]:
        msg = "The first version is waiting for the scan or the data owner's review." if core.is_owner(app, user.username, user.groups) \
            else "This app is not published yet."
        return page("Not published", f"<h1>{html.escape(app['title'])}</h1><p>{msg}</p>{_owner_line(app)}", 409)
    s = settings.all_settings()
    acked = db.one("select 1 from notice_acks where app_id=%s and username=%s and notice_version=%s",
                   (app_id, user.username, int(s["notice_version"])))
    if not acked:
        return _notice(app, s, next, from_ticket)
    # Same tab after a reload with an expired ticket: keep its sessionStorage (S-8).
    tab = None
    if from_ticket:
        old = tickets.decode(from_ticket, app_id, allow_expired=True)
        if old and old.user == user.username and old.max > time.time():
            tab = old.tab
    write = core.can_write(app, user.username, user.groups)
    idle_s, max_s = _limits()
    t = tickets.issue(app_id, user.username, write, groups, idle_s, max_s, tab=tab)
    sub = next.lstrip("/") if next and ".." not in next and "//" not in next else ""
    audit.record(user.username, "app.open", app_id=app_id, version_id=app["live_version"], roles=user.roles,
                 source=ip, detail={"write": write})
    r = RedirectResponse(f"/a/{app_id}/t/{t}/{quote(sub)}", 302)
    r.headers.update({"Referrer-Policy": "no-referrer", "Cache-Control": "no-store"})
    return r


def _notice(app: dict, s: dict, nxt: str, from_ticket: str) -> HTMLResponse:
    hidden = f"<input type='hidden' name='next' value='{html.escape(nxt)}'>" \
             f"<input type='hidden' name='from' value='{html.escape(from_ticket)}'>"
    body = (f"<h1>{html.escape(app['title'])}</h1>"
            f"<p><span class='tag'>Classification: {html.escape(app['classification'])}</span></p>"
            f"<p>{html.escape(s['notice_en'])}</p><p class='ar' lang='ar'>{html.escape(s['notice_ar'])}</p>"
            f"<p class='muted'>Purpose: {html.escape(app['purpose'])}</p>"
            f"<form method='post' action='/a/{app['id']}/ack'>{hidden}<button>Continue · متابعة</button></form>"
            f"{_owner_line(app)}")
    return page("Privacy notice", body)


@router.post("/a/{app_id}/ack")
def ack_notice(app_id: str, request: Request, next: str = Form(""), from_: str = Form("", alias="from")):
    same_origin_post(request)
    user = auth.apps_user(request)
    if not user or not core.ID_OK(app_id):
        return RedirectResponse(f"/a/{app_id}/", 303)
    v = int(settings.get("notice_version"))
    db.execute("insert into notice_acks(app_id, username, notice_version) values (%s,%s,%s) on conflict do nothing",
               (app_id, user.username, v))
    audit.record(user.username, "app.notice_ack", app_id=app_id, roles=user.roles, detail={"notice_version": v})
    q = [f"next={quote(next)}"] if next else []
    if from_:
        q.append(f"from={quote(from_)}")
    return RedirectResponse(f"/a/{app_id}/" + ("?" + "&".join(q) if q else ""), 303)


@router.post("/a/{app_id}/request-access")
def request_access(app_id: str, request: Request):
    """FR-13: a refused viewer asks; the owner is notified and can grant in one step."""
    same_origin_post(request)
    user = auth.apps_user(request)
    app = core.get_app(app_id) if core.ID_OK(app_id) else None
    if not user or not app or app["status"] == "deleted":
        return RedirectResponse(f"/a/{app_id}/", 303)
    with db.conn() as c:
        c.execute("insert into access_requests(app_id, username) values (%s,%s) on conflict (app_id, username) "
                  "do update set state='open', requested_at=now(), decided_by=null, decided_at=null", (app_id, user.username))
        core.notify_owners(c, app, "access_request", f"{user.name or user.username} asked to open '{app['title']}'")
        audit.record(user.username, "access.request", app_id=app_id, roles=user.roles, c=c)
    return RedirectResponse(f"/a/{app_id}/", 303)


# --------------------------------------------------------- ticket checks
def check(app_id: str, ticket: str) -> tuple[tickets.Ticket, dict]:
    """Every store call: ticket valid, app live, viewer still allowed (no cache, S-6)."""
    t = tickets.verify(ticket, app_id)
    app = core.get_app(app_id) if t else None
    if not t or not app or not still_allowed(app, t):
        raise HTTPException(401, "ticket invalid or expired", headers=CORS)
    return t, app


def still_allowed(app: dict, t: tickets.Ticket) -> bool:
    if app["status"] != "active" or core.is_expired(app) or not app["live_version"]:
        return False
    return core.view_match(app, t.user, t.groups) is not None


@router.get("/internal/auth")
def internal_auth(request: Request):
    """Nginx auth_request target: checks the ticket on every app file (cached 30 s by Nginx, S-6)."""
    app_id = request.headers.get("x-marsa-app", "")
    t = tickets.verify(request.headers.get("x-marsa-ticket", ""), app_id)
    app = core.get_app(app_id) if t else None
    if not t or not app or not still_allowed(app, t):
        return Response(status_code=401)
    return Response(status_code=200, headers={"X-Marsa-CSP": csp_for(app_id), "X-Marsa-Version": app["live_version"]})


# --------------------------------------------------------- storage script + API
def _scope(app: dict, user: str) -> str:
    return "" if app["scope"] == "shared" else user


def load_data(app: dict, user: str) -> dict:
    rows = db.all_rows("select key, value from app_data where app_id=%s and scope=%s", (app["id"], _scope(app, user)))
    return {r["key"]: r["value"] for r in rows}


def load_tab(app_id: str, t: tickets.Ticket) -> dict:
    rows = db.all_rows("select key, value from tab_data where app_id=%s and tab_id=%s and username=%s and expires_at > now()",
                       (app_id, t.tab, t.user))
    return {r["key"]: r["value"] for r in rows}


@router.options("/a/{app_id}/t/{ticket}/_marsa/{rest:path}")
def preflight(app_id: str, ticket: str, rest: str):
    return Response(status_code=204, headers=CORS)


@router.get("/a/{app_id}/t/{ticket}/_marsa/storage.js")
def storage_js(app_id: str, ticket: str):
    t, app = check(app_id, ticket)
    idle_s, _ = _limits()
    boot = {
        "app": app_id, "user": t.user, "canWrite": t.write, "scope": app["scope"], "ticket": ticket,
        "appBase": f"{get_config().apps_origin}/a/{app_id}/",
        "quotaBytes": int(settings.get("store_quota_mb")) * 1024 * 1024,
        "renewAfterMs": max(idle_s * 1000 // 3, 1000),
        "data": load_data(app, t.user), "session": load_tab(app_id, t),
    }
    js = STORAGE_JS.replace("__MARSA_BOOT__", json.dumps(boot, ensure_ascii=False).replace("</", "<\\/"))
    return Response(js, media_type="text/javascript", headers=CORS)


async def _body(request: Request) -> dict:
    raw = await request.body()
    if len(raw) > 8 * 1024 * 1024:
        raise HTTPException(413, "too large", headers=CORS)
    try:
        return json.loads(raw or b"{}")
    except ValueError:
        raise HTTPException(400, "bad json", headers=CORS)


def _as_json(v):
    """localStorage values are strings; keep them as JSON strings in JSONB."""
    return db.Jsonb(v)


@router.post("/a/{app_id}/t/{ticket}/_marsa/api/batch")
async def batch(app_id: str, ticket: str, request: Request):
    t, app = check(app_id, ticket)
    ops = (await _body(request)).get("ops", [])
    if not isinstance(ops, list) or len(ops) > 5000:
        raise HTTPException(400, "bad ops", headers=CORS)
    local_ops = [o for o in ops if isinstance(o, dict) and o.get("area") != "session"]
    session_ops = [o for o in ops if isinstance(o, dict) and o.get("area") == "session"]
    if local_ops and not t.write:
        audit.record(t.user, "data.write", app_id=app_id, result="refused_read_only")
        raise HTTPException(403, "read only", headers=CORS)
    scope = _scope(app, t.user)
    quota = int(settings.get("store_quota_mb")) * 1024 * 1024
    with db.conn() as c:
        for op in local_ops:
            kind, key = op.get("op"), str(op.get("k", ""))
            if kind == "set":
                c.execute("insert into app_data(app_id, scope, key, value, changed_by) values (%s,%s,%s,%s,%s) "
                          "on conflict (app_id, scope, key) do update set value=excluded.value, "
                          "changed_by=excluded.changed_by, changed_at=now()",
                          (app_id, scope, key, _as_json(op.get("v")), t.user))
            elif kind == "remove":
                c.execute("delete from app_data where app_id=%s and scope=%s and key=%s", (app_id, scope, key))
            elif kind == "clear":
                c.execute("delete from app_data where app_id=%s and scope=%s", (app_id, scope))
        if local_ops:
            used = c.execute("select coalesce(sum(length(key) + length(value::text)), 0) * 2 as used from app_data "
                             "where app_id=%s and scope=%s", (app_id, scope)).fetchone()["used"]
            if used > quota * 1.1:
                raise HTTPException(413, "quota exceeded", headers=CORS)  # rolls back
        for op in session_ops:
            kind, key = op.get("op"), str(op.get("k", ""))
            if kind == "set":
                c.execute("insert into tab_data(app_id, tab_id, username, key, value, expires_at) "
                          "values (%s,%s,%s,%s,%s, to_timestamp(%s)) on conflict (app_id, tab_id, key) "
                          "do update set value=excluded.value, expires_at=excluded.expires_at",
                          (app_id, t.tab, t.user, key, _as_json(op.get("v")), t.max))
            elif kind == "remove":
                c.execute("delete from tab_data where app_id=%s and tab_id=%s and key=%s", (app_id, t.tab, key))
            elif kind == "clear":
                c.execute("delete from tab_data where app_id=%s and tab_id=%s", (app_id, t.tab))
        if local_ops:
            audit.record(t.user, "data.write", app_id=app_id, version_id=app["live_version"],
                         detail={"ops": len(local_ops), "scope": "viewer" if scope else "shared"}, c=c)
    idle_s, _ = _limits()
    return JSONResponse({"ok": True, "n": len(ops)}, headers={**CORS, "X-Marsa-Ticket": tickets.renew(t, idle_s)})


@router.post("/a/{app_id}/t/{ticket}/_marsa/api/renew")
def renew(app_id: str, ticket: str):
    t, _ = check(app_id, ticket)
    idle_s, _ = _limits()
    return JSONResponse({"ok": True}, headers={**CORS, "X-Marsa-Ticket": tickets.renew(t, idle_s)})


@router.post("/a/{app_id}/t/{ticket}/_marsa/api/log")
async def log_event(app_id: str, ticket: str, request: Request):
    t, _ = check(app_id, ticket)
    ev = str((await _body(request)).get("event", ""))[:40]
    if ev == "write_refused":
        audit.record(t.user, "data.write", app_id=app_id, result="refused_read_only")
    return JSONResponse({"ok": True}, headers=CORS)


@router.get("/a/{app_id}/t/{ticket}/_marsa/api/items")
def items(app_id: str, ticket: str):
    t, app = check(app_id, ticket)
    return JSONResponse(load_data(app, t.user), headers=CORS)

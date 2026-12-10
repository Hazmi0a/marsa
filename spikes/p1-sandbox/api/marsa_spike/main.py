"""Project Marsa P1 spike API: access ticket (HD-03) + storage script (HD-04).

Throwaway-friendly. SQLite stands in for PostgreSQL (the app-data table has
the same shape: app, scope, key, JSON value, changed by, changed at), a local
folder stands in for object storage, and a stub sign-in stands in for
Keycloak. None of those are the unknowns this spike tests.
"""
from __future__ import annotations

import hashlib
import hmac
import html
import json
import os
import re
import sqlite3
import time
from pathlib import Path
from urllib.parse import quote

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse, Response

from . import publish as pub
from . import tickets

DATA = Path(os.environ.get("MARSA_DATA", "/srv/marsa"))
APPS_ORIGIN = os.environ.get("MARSA_APPS_ORIGIN", "http://apps.localhost:8080")
PORTAL_ORIGIN = os.environ.get("MARSA_PORTAL_ORIGIN", "http://portal.localhost:8080")
# Client-wide outside-host allowlist (FR-34), admin-managed in the build.
ALLOWLIST = os.environ.get("MARSA_ALLOWLIST", "http://fonts-ok.localhost:8080 http://fx-ok.localhost:8080").split()
QUOTA_BYTES = int(os.environ.get("MARSA_QUOTA_BYTES", str(5 * 1024 * 1024)))  # browser-like default
SSO_SECRET = os.environ.get("MARSA_SSO_SECRET", "spike-only-sso-secret").encode()
TESTAPPS = Path(os.environ.get("MARSA_TESTAPPS", "/srv/testapps"))
STORAGE_JS = (Path(__file__).parent / "storage.js").read_text()

# Stub directory (Keycloak + client IdP in the build).
USERS = {"alice": "Alice (owner)", "carol": "Carol (editor)", "bob": "Bob (read-only viewer)", "dave": "Dave (not on any list)"}

SANDBOX = ("sandbox allow-scripts allow-forms allow-downloads allow-modals "
           "allow-top-navigation-to-custom-protocols")

app = FastAPI(title="Marsa P1 spike")
ID_RE = re.compile(r"^[A-Za-z0-9_-]{4,40}$")


# --------------------------------------------------------------------------- db
def db() -> sqlite3.Connection:
    c = sqlite3.connect(DATA / "marsa.db")
    c.row_factory = sqlite3.Row
    return c


def init_db() -> None:
    DATA.mkdir(parents=True, exist_ok=True)
    with db() as c:
        c.executescript("""
        create table if not exists apps(id text primary key, name text, owner text, cfg text);
        create table if not exists app_data(app text, scope text, key text, value text,
            changed_by text, changed_at real, primary key(app, scope, key));
        create table if not exists audit(at real, who text, app text, event text, detail text);
        """)


def audit(who: str, app_id: str, event: str, detail: str = "") -> None:
    with db() as c:
        c.execute("insert into audit values(?,?,?,?,?)", (time.time(), who, app_id, event, detail))


def get_app(app_id: str) -> dict | None:
    with db() as c:
        r = c.execute("select * from apps where id=?", (app_id,)).fetchone()
    if not r:
        return None
    d = dict(r)
    d.update(json.loads(d.pop("cfg")))
    return d


def save_app(app_id: str, name: str, owner: str, cfg: dict) -> None:
    with db() as c:
        c.execute("insert or replace into apps values(?,?,?,?)", (app_id, name, owner, json.dumps(cfg)))


def can_view(a: dict, user: str) -> bool:
    return user == a["owner"] or user in a["viewers"]


def can_write(a: dict, user: str) -> bool:
    # Owner's write rule (FR-28): "all" viewers, or named editors only.
    if user == a["owner"]:
        return True
    return can_view(a, user) and (a["write_rule"] == "all" or user in a["editors"])


def scope_for(a: dict, user: str) -> str:
    # Shared (default): one key set for all. Per viewer: one key set each (HD-18).
    return "" if a["scope"] == "shared" else user


def csp_for(a: dict) -> str:
    base = f"{APPS_ORIGIN}/a/{a['id']}/"
    me = "'self'" if a.get("csp_mode") == "self" else base
    allow = " ".join(ALLOWLIST)
    return "; ".join([
        SANDBOX,
        "default-src 'none'",
        f"script-src {me} 'unsafe-inline' {allow}",
        f"style-src {me} 'unsafe-inline' {allow}",
        f"img-src {me} data: blob: {allow}",
        f"font-src {me} data: blob: {allow}",
        f"media-src {me} data: blob:",
        f"connect-src {me} {allow}",
        f"form-action {me}",
        "frame-src 'none'",
        "worker-src blob:",
        "base-uri 'none'",
        "frame-ancestors 'none'",
    ])


# ------------------------------------------------------------------- seeding
SEED = {
    # id: (folder, name, cfg)
    "dash7k2m9q": ("dashboard", "Team KPI dashboard (synthetic)", {"scope": "shared", "write_rule": "editors"}),
    "quest4n8w2": ("questionnaire", "Multi-respondent questionnaire (synthetic)", {"scope": "viewer", "write_rule": "all"}),
    "multi3p6r1": ("multipage", "Multi-file app (synthetic)", {"scope": "shared", "write_rule": "editors"}),
    "probe5s1lf": ("probe", "CSP 'self' probe", {"scope": "shared", "write_rule": "editors", "csp_mode": "self"}),
    "check8x3v7": ("selfcheck", "Spike self-check (open in each browser)", {"scope": "viewer", "write_rule": "all"}),
}


@app.on_event("startup")
def startup() -> None:
    init_db()
    if os.environ.get("MARSA_SEED", "1") == "1" and TESTAPPS.exists():
        for app_id, (folder, name, cfg) in SEED.items():
            if get_app(app_id):
                continue
            full = {"viewers": ["carol", "bob"], "editors": ["carol"], **cfg}
            save_app(app_id, name, "alice", full)
            pub.publish_dir(DATA, app_id, TESTAPPS / folder)


# ------------------------------------------------------- stub SSO (apps host)
def sso_cookie(user: str) -> str:
    sig = hmac.new(SSO_SECRET, user.encode(), hashlib.sha256).hexdigest()[:32]
    return f"{user}.{sig}"


def sso_user(request: Request, name: str = "marsa_sso") -> str | None:
    v = request.cookies.get(name, "")
    user, _, sig = v.partition(".")
    if user in USERS and hmac.compare_digest(sig, sso_cookie(user).partition(".")[2]):
        return user
    return None


def safe_next(nxt: str) -> str:
    if not nxt or not nxt.startswith("/") or nxt.startswith("//") or "\\" in nxt:
        return "/"
    return nxt


@app.get("/_sso/login", response_class=HTMLResponse)
def sso_login(next: str = "/", as_: str | None = None, request: Request = None):
    """Stand-in for the Keycloak login on the apps client. ?as_=<user> for tests."""
    nxt = safe_next(next)
    if as_ in USERS:
        r = RedirectResponse(nxt, 302)
        # Host-only, HttpOnly, Lax: sent on top-level navigations to the apps host only.
        r.set_cookie("marsa_sso", sso_cookie(as_), httponly=True, samesite="lax", path="/")
        return r
    links = "".join(f'<li><a href="/_sso/login?next={quote(nxt)}&as_={u}">{html.escape(n)}</a></li>' for u, n in USERS.items())
    return f"<h1>Stub sign-in (Keycloak stand-in)</h1><ul>{links}</ul>"


# ------------------------------------------------------------ open an app
@app.get("/a/{app_id}")
@app.get("/a/{app_id}/")
def open_app(app_id: str, request: Request, next: str = ""):
    """Access check on open (S2). Issues the ticket and redirects into it."""
    a = get_app(app_id) if ID_RE.match(app_id) else None
    if not a:
        raise HTTPException(404, "No such app")
    user = sso_user(request)
    if not user:
        here = f"/a/{app_id}/" + (f"?next={quote(next)}" if next else "")
        return RedirectResponse(f"/_sso/login?next={quote(here)}", 302)
    if not can_view(a, user):
        audit(user, app_id, "open_refused")
        return HTMLResponse(f"<h1>No access</h1><p>{html.escape(a['name'])}: you are not on the viewer list. "
                            f"<a href='#'>Request access</a></p>", 403)
    t = tickets.issue(app_id, user, can_write(a, user))
    sub = next.lstrip("/") if next and ".." not in next else ""
    audit(user, app_id, "open", f"write={can_write(a, user)}")
    r = RedirectResponse(f"/a/{app_id}/t/{t}/{sub}", 302)
    r.headers["Referrer-Policy"] = "no-referrer"
    r.headers["Cache-Control"] = "no-store"
    return r


@app.get("/internal/auth")
def internal_auth(request: Request):
    """Nginx auth_request target: checks the ticket on every app file."""
    app_id = request.headers.get("x-marsa-app", "")
    t = tickets.verify(request.headers.get("x-marsa-ticket", ""), app_id)
    a = get_app(app_id) if t else None
    if not t or not a or not can_view(a, t.user):
        return Response(status_code=401)
    return Response(status_code=200, headers={"X-Marsa-CSP": csp_for(a)})


# ------------------------------------------------------ storage script + API
CORS = {"Access-Control-Allow-Origin": "*", "Access-Control-Expose-Headers": "X-Marsa-Ticket",
        "Access-Control-Allow-Methods": "GET, POST", "Access-Control-Allow-Headers": "Content-Type",
        "Access-Control-Max-Age": "600", "Cache-Control": "no-store"}


def check(app_id: str, ticket: str):
    t = tickets.verify(ticket, app_id)
    a = get_app(app_id) if t else None
    if not t or not a or not can_view(a, t.user):  # viewer removed -> refused at once
        raise HTTPException(401, "ticket invalid or expired", headers=CORS)
    return t, a


def load_data(a: dict, user: str) -> dict:
    with db() as c:
        rows = c.execute("select key, value from app_data where app=? and scope=?", (a["id"], scope_for(a, user))).fetchall()
    return {r["key"]: json.loads(r["value"]) for r in rows}


@app.options("/a/{app_id}/t/{ticket}/_marsa/{rest:path}")
def preflight(app_id: str, ticket: str, rest: str):
    return Response(status_code=204, headers=CORS)


@app.get("/a/{app_id}/t/{ticket}/_marsa/storage.js")
def storage_js(app_id: str, ticket: str, request: Request):
    t, a = check(app_id, ticket)
    boot = {
        "app": app_id, "user": t.user, "canWrite": t.write, "scope": a["scope"],
        "ticket": ticket, "appBase": f"{APPS_ORIGIN}/a/{app_id}/", "quotaBytes": QUOTA_BYTES,
        "renewAfterMs": max(tickets.IDLE_SECONDS * 1000 // 3, 1000),
        "data": load_data(a, t.user),
        "cookieSeen": bool(request.headers.get("cookie")),
    }
    js = STORAGE_JS.replace("__MARSA_BOOT__", json.dumps(boot).replace("</", "<\\/"))
    return Response(js, media_type="text/javascript", headers={**CORS, "Referrer-Policy": "no-referrer"})


async def body_json(request: Request) -> dict:
    raw = await request.body()
    try:
        return json.loads(raw or b"{}")
    except ValueError:
        raise HTTPException(400, "bad json", headers=CORS)


@app.post("/a/{app_id}/t/{ticket}/_marsa/api/batch")
async def batch(app_id: str, ticket: str, request: Request):
    t, a = check(app_id, ticket)
    if not t.write:
        audit(t.user, app_id, "write_refused")
        raise HTTPException(403, "read only", headers=CORS)
    ops = (await body_json(request)).get("ops", [])
    scope = scope_for(a, t.user)
    now = time.time()
    with db() as c:
        for op in ops:
            if op.get("op") == "set":
                c.execute("insert or replace into app_data values(?,?,?,?,?,?)",
                          (app_id, scope, str(op["k"]), json.dumps(op.get("v")), t.user, now))
            elif op.get("op") == "remove":
                c.execute("delete from app_data where app=? and scope=? and key=?", (app_id, scope, str(op["k"])))
            elif op.get("op") == "clear":
                c.execute("delete from app_data where app=? and scope=?", (app_id, scope))
        used = c.execute("select coalesce(sum(length(key)+length(value)),0)*2 from app_data where app=? and scope=?",
                         (app_id, scope)).fetchone()[0]
        if used > QUOTA_BYTES * 1.1:
            c.rollback()
            raise HTTPException(413, "quota", headers=CORS)
    audit(t.user, app_id, "data_write", f"{len(ops)} ops")
    return JSONResponse({"ok": True, "n": len(ops), "origin": request.headers.get("origin"),
                         "cookieSeen": bool(request.headers.get("cookie"))},
                        headers={**CORS, "X-Marsa-Ticket": tickets.renew(t)})


@app.post("/a/{app_id}/t/{ticket}/_marsa/api/renew")
def renew(app_id: str, ticket: str):
    t, a = check(app_id, ticket)
    return JSONResponse({"ok": True}, headers={**CORS, "X-Marsa-Ticket": tickets.renew(t)})


@app.post("/a/{app_id}/t/{ticket}/_marsa/api/log")
async def log_event(app_id: str, ticket: str, request: Request):
    t, a = check(app_id, ticket)
    ev = str((await body_json(request)).get("event", ""))[:40]
    audit(t.user, app_id, ev)
    return JSONResponse({"ok": True}, headers=CORS)


@app.get("/a/{app_id}/t/{ticket}/_marsa/api/items")
def items(app_id: str, ticket: str):
    t, a = check(app_id, ticket)
    return JSONResponse(load_data(a, t.user), headers=CORS)


# ------------------------------------------------------------- portal (stub)
def portal_user(request: Request) -> str:
    u = sso_user(request, "marsa_portal")
    if not u:
        raise HTTPException(401, "sign in at /login")
    return u


@app.get("/portal/login")
def portal_login(as_: str = "alice"):
    r = RedirectResponse("/", 302)
    if as_ in USERS:
        r.set_cookie("marsa_portal", sso_cookie(as_), httponly=True, samesite="lax", path="/")
    return r


@app.get("/portal/", response_class=HTMLResponse)
def portal_home(request: Request):
    user = sso_user(request, "marsa_portal")
    if not user:
        return "<h1>Marsa portal (spike)</h1>" + "".join(f'<p><a href="/login?as_={u}">Sign in as {n}</a></p>' for u, n in USERS.items())
    with db() as c:
        rows = c.execute("select id from apps").fetchall()
    li = []
    for r in rows:
        a = get_app(r["id"])
        if can_view(a, user):
            link = f"{APPS_ORIGIN}/a/{a['id']}/"
            extra = f' · <a href="/apps/{a["id"]}/export">export data</a>' if user == a["owner"] else ""
            li.append(f'<li><a href="{link}">{html.escape(a["name"])}</a> <code>{link}</code> scope={a["scope"]}{extra}</li>')
    form = """<h2>Upload / re-upload</h2><form method=post action=/upload enctype=multipart/form-data>
      <input type=file name=file accept=.html,.zip required> app id (blank = new) <input name=app_id>
      scope <select name=scope><option>shared<option>viewer</select> <button>Publish</button></form>"""
    return f"<h1>Marsa portal (spike)</h1><p>Signed in as {user}</p><ul>{''.join(li)}</ul>{form}<p><a href=/audit>audit log</a></p>"


@app.post("/portal/upload")
async def portal_upload(request: Request, file: UploadFile = File(...), app_id: str = Form(""), scope: str = Form("shared")):
    user = portal_user(request)
    content = await file.read()
    if app_id:
        a = get_app(app_id)
        if not a or a["owner"] != user:
            raise HTTPException(403, "not your app")
    else:
        app_id = os.urandom(6).hex()
        save_app(app_id, file.filename, user, {"scope": scope if scope in ("shared", "viewer") else "shared",
                                               "write_rule": "editors", "viewers": ["carol", "bob"], "editors": ["carol"]})
    version = pub.publish(DATA, app_id, file.filename or "index.html", content)
    audit(user, app_id, "publish", version)
    return JSONResponse({"app_id": app_id, "version": version, "link": f"{APPS_ORIGIN}/a/{app_id}/"})


@app.get("/portal/apps/{app_id}/export")
def portal_export(app_id: str, request: Request):
    """FR-30 / FR-33: owner exports app data; per-viewer apps give one entry per viewer."""
    user = portal_user(request)
    a = get_app(app_id)
    if not a or a["owner"] != user:
        raise HTTPException(403)
    out: dict = {}
    with db() as c:
        for r in c.execute("select scope, key, value from app_data where app=?", (app_id,)):
            out.setdefault(r["scope"] or "_shared", {})[r["key"]] = json.loads(r["value"])
    audit(user, app_id, "export")
    return JSONResponse(out)


@app.get("/portal/audit", response_class=PlainTextResponse)
def portal_audit(request: Request):
    portal_user(request)
    with db() as c:
        rows = c.execute("select * from audit order by at desc limit 200").fetchall()
    return "\n".join(f"{time.strftime('%H:%M:%S', time.localtime(r['at']))} {r['who']:6} {r['app']:12} {r['event']} {r['detail']}" for r in rows)


@app.get("/portal/_test/expired-ticket")
def test_expired_ticket(app_id: str, user: str):
    """Test hook (spike only): a genuine ticket whose idle time has run out."""
    return {"ticket": tickets.issue(app_id, user, False, now=time.time() - tickets.IDLE_SECONDS - 60)}


@app.get("/portal/_test/audit")
def test_audit():
    """Test hook: audit rows as JSON (spike only)."""
    with db() as c:
        return [dict(r) for r in c.execute("select * from audit order by at")]

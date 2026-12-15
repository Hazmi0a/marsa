"""Project Marsa P1 spike API: access ticket (HD-03) + storage script (HD-04).

Throwaway-friendly. Two ways to run:

- gateway mode (default): Nginx in front checks tickets (auth_request), adds
  the sandbox/CSP headers and serves app files; this API does the rest.
  Separate hosts: apps.localhost, portal.localhost.
- single mode (MARSA_MODE=single, and always on Vercel): this API also does
  the gateway's job (ticket check, headers, file serving). One host; the
  portal lives under /portal/. Used for the hosted test copy.

Stand-ins: SQLite (or any PostgreSQL via DATABASE_URL / POSTGRES_URL, e.g.
Vercel's Neon) for the platform database, a local folder for object storage,
a stub sign-in for Keycloak. None of those are what the spike tests.
"""
from __future__ import annotations

import hashlib
import hmac
import html
import json
import mimetypes
import os
import re
import sqlite3
import time
from pathlib import Path
from urllib.parse import quote

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse, Response

from . import publish as pub
from . import tickets

ON_VERCEL = bool(os.environ.get("VERCEL"))
MODE = os.environ.get("MARSA_MODE", "single" if ON_VERCEL else "gateway")
SINGLE = MODE == "single"
DATA = Path(os.environ.get("MARSA_DATA", "/tmp/marsa" if ON_VERCEL else "/srv/marsa"))
# Empty = take the origin from the request (single mode on Vercel).
APPS_ORIGIN = os.environ.get("MARSA_APPS_ORIGIN", "" if SINGLE else "http://apps.localhost:8080")
PORTAL = "/portal" if SINGLE else ""   # portal path prefix as the browser sees it

# Outside hosts used by the synthetic apps. Locally these are Nginx stubs;
# on the hosted copy they default to real public services.
if ON_VERCEL:
    _OUT = {"fonts": "https://fonts.googleapis.com", "fonts2": "https://fonts.gstatic.com",
            "fx": "https://open.er-api.com", "fx_path": "/v6/latest/USD", "blocked": "https://api.github.com"}
else:
    _OUT = {"fonts": "http://fonts-ok.localhost:8080", "fonts2": "", "fx": "http://fx-ok.localhost:8080",
            "fx_path": "/rate", "blocked": "http://blocked.localhost:8080"}
OUT = {k: os.environ.get(f"MARSA_OUT_{k.upper()}", v) for k, v in _OUT.items()}
# Client-wide outside-host allowlist (FR-34), admin-managed in the build.
ALLOWLIST = os.environ.get("MARSA_ALLOWLIST", " ".join(x for x in (OUT["fonts"], OUT["fonts2"], OUT["fx"]) if x)).split()

QUOTA_BYTES = int(os.environ.get("MARSA_QUOTA_BYTES", str(5 * 1024 * 1024)))  # browser-like default
SSO_SECRET = os.environ.get("MARSA_SSO_SECRET", tickets.SECRET.decode() + "-sso").encode()
SPIKE_PASSWORD = os.environ.get("MARSA_SPIKE_PASSWORD", "")  # shared password on the stub sign-in (hosted copy)
TESTAPPS = Path(os.environ.get("MARSA_TESTAPPS", str(Path(__file__).resolve().parents[2] / "testapps")))
STORAGE_JS = (Path(__file__).parent / "storage.js").read_text()
DB_URL = os.environ.get("DATABASE_URL") or os.environ.get("POSTGRES_URL") or ""

# Stub directory (Keycloak + client IdP in the build).
USERS = {"alice": "Alice (owner)", "carol": "Carol (editor)", "bob": "Bob (read-only viewer)", "dave": "Dave (not on any list)"}

SANDBOX = ("sandbox allow-scripts allow-forms allow-downloads allow-modals "
           "allow-top-navigation-to-custom-protocols")

app = FastAPI(title="Marsa P1 spike")
ID_RE = re.compile(r"^[A-Za-z0-9_-]{4,40}$")


# --------------------------------------------------------------------------- db
class DB:
    """Tiny wrapper so the same SQL runs on SQLite and PostgreSQL."""

    def __init__(self):
        if DB_URL:
            import psycopg
            from psycopg.rows import dict_row
            self.pg = True
            self.c = psycopg.connect(DB_URL, row_factory=dict_row, autocommit=False)
        else:
            self.pg = False
            DATA.mkdir(parents=True, exist_ok=True)
            self.c = sqlite3.connect(DATA / "marsa.db")
            self.c.row_factory = sqlite3.Row

    def x(self, sql: str, args=()):
        if self.pg:
            sql = sql.replace("?", "%s").replace(" blob", " bytea").replace(" real", " double precision")
        return self.c.execute(sql, args)

    def upsert(self, table: str, cols: list[str], key: list[str], vals: tuple):
        ph = ",".join("?" * len(cols))
        upd = ",".join(f"{c}=excluded.{c}" for c in cols if c not in key) or f"{key[0]}=excluded.{key[0]}"
        self.x(f"insert into {table}({','.join(cols)}) values({ph}) on conflict({','.join(key)}) do update set {upd}", vals)

    def __enter__(self):
        return self

    def __exit__(self, exc, *a):
        if exc:
            self.c.rollback()
        else:
            self.c.commit()
        self.c.close()


def db() -> DB:
    return DB()


def init_db() -> None:
    with db() as d:
        for s in (
            "create table if not exists apps(id text primary key, name text, owner text, cfg text)",
            "create table if not exists app_data(app text, scope text, key text, value text, changed_by text, changed_at real, primary key(app, scope, key))",
            "create table if not exists audit(at real, who text, app text, event text, detail text)",
            # latest uploaded original per app, so any (serverless) instance can rebuild the served copy
            "create table if not exists originals(app text primary key, filename text, content blob, rev integer)",
        ):
            d.x(s)


def audit(who: str, app_id: str, event: str, detail: str = "") -> None:
    with db() as d:
        d.x("insert into audit values(?,?,?,?,?)", (time.time(), who, app_id, event, detail))


def get_app(app_id: str) -> dict | None:
    with db() as d:
        r = d.x("select * from apps where id=?", (app_id,)).fetchone()
    if not r:
        return None
    a = dict(r)
    a.update(json.loads(a.pop("cfg")))
    return a


def save_app(app_id: str, name: str, owner: str, cfg: dict) -> None:
    with db() as d:
        d.upsert("apps", ["id", "name", "owner", "cfg"], ["id"], (app_id, name, owner, json.dumps(cfg)))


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


def origin_of(request: Request) -> str:
    if APPS_ORIGIN:
        return APPS_ORIGIN
    proto = request.headers.get("x-forwarded-proto", request.url.scheme)
    host = request.headers.get("x-forwarded-host", request.headers.get("host", request.url.netloc))
    return f"{proto}://{host}"


def csp_for(a: dict, origin: str) -> str:
    base = f"{origin}/a/{a['id']}/"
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


def seed_text(text: str) -> str:
    """Point the synthetic apps at this deployment's outside hosts."""
    return (text.replace("http://fonts-ok.localhost:8080/css", OUT["fonts"] + ("/css2?family=Noto+Kufi+Arabic" if ON_VERCEL else "/css"))
                .replace("http://fx-ok.localhost:8080/rate", OUT["fx"] + OUT["fx_path"])
                .replace("http://blocked.localhost:8080/rate", OUT["blocked"] + "/zen")
                .replace("http://portal.localhost:8080/", PORTAL + "/" if SINGLE else "http://portal.localhost:8080/"))


def ensure_live(app_id: str) -> None:
    """Make sure this instance has the app's current served copy (serverless instances start empty)."""
    a = get_app(app_id)
    if not a:
        return
    rev = str(a.get("rev", 0))
    marker = DATA / "published" / app_id / ".rev"
    if marker.exists() and marker.read_text() == rev and (DATA / "published" / app_id / "live").exists():
        return
    with db() as d:
        o = d.x("select filename, content from originals where app=?", (app_id,)).fetchone()
    if o:
        pub.publish(DATA, app_id, o["filename"], bytes(o["content"]))
    elif app_id in SEED:
        pub.publish_dir(DATA, app_id, TESTAPPS / SEED[app_id][0], transform=seed_text)
    else:
        return
    marker.write_text(rev)


_ready = False


def ensure_ready() -> None:
    global _ready
    if _ready:
        return
    init_db()
    if os.environ.get("MARSA_SEED", "1") == "1" and TESTAPPS.exists():
        for app_id, (folder, name, cfg) in SEED.items():
            if not get_app(app_id):
                save_app(app_id, name, "alice", {"viewers": ["carol", "bob"], "editors": ["carol"], "rev": 0, **cfg})
            if not SINGLE:
                ensure_live(app_id)  # gateway mode: Nginx serves straight from the folder
    _ready = True


@app.middleware("http")
async def ready_mw(request: Request, call_next):
    ensure_ready()
    return await call_next(request)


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


def password_ok(pw: str | None) -> bool:
    return not SPIKE_PASSWORD or hmac.compare_digest(pw or "", SPIKE_PASSWORD)


def login_page(action: str, nxt: str, title: str, error: str = "") -> str:
    pw = '<p>Spike password <input name="pw" type="password" required></p>' if SPIKE_PASSWORD else ""
    opts = "".join(f'<p><button name="as_" value="{u}">{html.escape(n)}</button></p>' for u, n in USERS.items())
    err = f"<p style='color:#b00'>{html.escape(error)}</p>" if error else ""
    return (f"<!DOCTYPE html><meta charset=utf-8><meta name=viewport content='width=device-width'>"
            f"<title>{title}</title><body style='font-family:system-ui;margin:2rem'><h1>{title}</h1>{err}"
            f"<form method=get action='{action}'><input type=hidden name=next value='{html.escape(nxt)}'>{pw}"
            f"<p>Sign in as:</p>{opts}</form>")


@app.get("/_sso/login", response_class=HTMLResponse)
def sso_login(request: Request, next: str = "/", as_: str | None = None, pw: str | None = None):
    """Stand-in for the Keycloak login on the apps client. ?as_=<user> for tests."""
    nxt = safe_next(next)
    if as_ in USERS and password_ok(pw):
        r = RedirectResponse(nxt, 302)
        # Host-only, HttpOnly, Lax: sent on top-level navigations to the apps host only.
        r.set_cookie("marsa_sso", sso_cookie(as_), httponly=True, samesite="lax", path="/",
                     secure=request.url.scheme == "https" or ON_VERCEL)
        return r
    return login_page("/_sso/login", nxt, "Stub sign-in (Keycloak stand-in)", "Wrong password" if as_ else "")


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
    """Nginx auth_request target (gateway mode): checks the ticket on every app file."""
    app_id = request.headers.get("x-marsa-app", "")
    t = tickets.verify(request.headers.get("x-marsa-ticket", ""), app_id)
    a = get_app(app_id) if t else None
    if not t or not a or not can_view(a, t.user):
        return Response(status_code=401)
    return Response(status_code=200, headers={"X-Marsa-CSP": csp_for(a, origin_of(request))})


# ------------------------------------------------------ storage script + API
CORS = {"Access-Control-Allow-Origin": "*", "Access-Control-Expose-Headers": "X-Marsa-Ticket",
        "Access-Control-Allow-Methods": "GET, POST", "Access-Control-Allow-Headers": "Content-Type",
        "Access-Control-Max-Age": "600", "Cache-Control": "no-store", "Referrer-Policy": "no-referrer",
        "X-Content-Type-Options": "nosniff"}


def check(app_id: str, ticket: str):
    t = tickets.verify(ticket, app_id)
    a = get_app(app_id) if t else None
    if not t or not a or not can_view(a, t.user):  # viewer removed -> refused at once
        raise HTTPException(401, "ticket invalid or expired", headers=CORS)
    return t, a


def load_data(a: dict, user: str) -> dict:
    with db() as d:
        rows = d.x("select key, value from app_data where app=? and scope=?", (a["id"], scope_for(a, user))).fetchall()
    return {r["key"]: json.loads(r["value"]) for r in rows}


@app.options("/a/{app_id}/t/{ticket}/_marsa/{rest:path}")
def preflight(app_id: str, ticket: str, rest: str):
    return Response(status_code=204, headers=CORS)


@app.get("/a/{app_id}/t/{ticket}/_marsa/storage.js")
def storage_js(app_id: str, ticket: str, request: Request):
    t, a = check(app_id, ticket)
    boot = {
        "app": app_id, "user": t.user, "canWrite": t.write, "scope": a["scope"],
        "ticket": ticket, "appBase": f"{origin_of(request)}/a/{app_id}/", "quotaBytes": QUOTA_BYTES,
        "renewAfterMs": max(tickets.IDLE_SECONDS * 1000 // 3, 1000),
        "data": load_data(a, t.user),
        "cookieSeen": bool(request.headers.get("cookie")),
    }
    js = STORAGE_JS.replace("__MARSA_BOOT__", json.dumps(boot).replace("</", "<\\/"))
    return Response(js, media_type="text/javascript", headers=CORS)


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
    with db() as d:
        for op in ops:
            if op.get("op") == "set":
                d.upsert("app_data", ["app", "scope", "key", "value", "changed_by", "changed_at"], ["app", "scope", "key"],
                         (app_id, scope, str(op["k"]), json.dumps(op.get("v")), t.user, now))
            elif op.get("op") == "remove":
                d.x("delete from app_data where app=? and scope=? and key=?", (app_id, scope, str(op["k"])))
            elif op.get("op") == "clear":
                d.x("delete from app_data where app=? and scope=?", (app_id, scope))
        used = d.x("select coalesce(sum(length(key)+length(value)),0)*2 as used from app_data where app=? and scope=?",
                   (app_id, scope)).fetchone()["used"]
        if used > QUOTA_BYTES * 1.1:
            raise HTTPException(413, "quota", headers=CORS)  # rolls back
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


# -------------------------------------------- app files (single mode only)
def is_document(request: Request) -> bool:
    dest = request.headers.get("sec-fetch-dest")
    return dest == "document" or (dest is None and "text/html" in request.headers.get("accept", ""))


if SINGLE:
    @app.get("/a/{app_id}/t/{ticket}/{path:path}")
    def app_file(app_id: str, ticket: str, path: str, request: Request):
        """The gateway's job when there is no Nginx: ticket check, headers, file."""
        t = tickets.verify(ticket, app_id)
        a = get_app(app_id) if t else None
        if not t or not a or not can_view(a, t.user):
            if is_document(request) and ID_RE.match(app_id):
                return RedirectResponse(f"/a/{app_id}/?next=/{quote(path)}", 302)
            return Response(status_code=401)
        ensure_live(app_id)
        live = (DATA / "published" / app_id / "live").resolve()
        f = (live / path).resolve()
        if f.is_dir():
            f = f / "index.html"
        if live not in f.parents or not f.is_file():
            return Response(status_code=404, headers={"Content-Security-Policy": csp_for(a, origin_of(request))})
        ctype = mimetypes.guess_type(f.name)[0] or "application/octet-stream"
        return FileResponse(f, media_type=ctype, headers={
            "Content-Security-Policy": csp_for(a, origin_of(request)),
            "Referrer-Policy": "no-referrer", "X-Content-Type-Options": "nosniff",
            "Cross-Origin-Opener-Policy": "same-origin", "Cache-Control": "private, no-cache",
            "Access-Control-Allow-Origin": "*",
        })

    @app.get("/")
    def root():
        return RedirectResponse("/portal/", 302)


# ------------------------------------------------------------- portal (stub)
def portal_user(request: Request) -> str:
    u = sso_user(request, "marsa_portal")
    if not u:
        raise HTTPException(401, f"sign in at {PORTAL}/")
    return u


@app.get("/portal/login")
def portal_login(request: Request, as_: str = "alice", pw: str | None = None):
    if as_ not in USERS or not password_ok(pw):
        return HTMLResponse(login_page(f"{PORTAL}/login", "/", "Marsa portal (spike)", "Wrong password"), 401)
    r = RedirectResponse(f"{PORTAL}/", 302)
    r.set_cookie("marsa_portal", sso_cookie(as_), httponly=True, samesite="lax", path=PORTAL or "/",
                 secure=request.url.scheme == "https" or ON_VERCEL)
    return r


@app.get("/portal/", response_class=HTMLResponse)
def portal_home(request: Request):
    user = sso_user(request, "marsa_portal")
    if not user:
        return login_page(f"{PORTAL}/login", "/", "Marsa portal (spike)")
    origin = origin_of(request) if SINGLE else APPS_ORIGIN
    with db() as d:
        rows = d.x("select id from apps order by id").fetchall()
    li = []
    for r in rows:
        a = get_app(r["id"])
        if can_view(a, user):
            link = f"{origin}/a/{a['id']}/"
            extra = f' · <a href="{PORTAL}/apps/{a["id"]}/export">export data</a>' if user == a["owner"] else ""
            li.append(f'<li><a href="{link}">{html.escape(a["name"])}</a> <code>{link}</code> scope={a["scope"]}{extra}</li>')
    form = f"""<h2>Upload / re-upload</h2><form method=post action={PORTAL}/upload enctype=multipart/form-data>
      <input type=file name=file accept=.html,.zip required> app id (blank = new) <input name=app_id>
      scope <select name=scope><option>shared<option>viewer</select> <button>Publish</button></form>
      <p><small>Synthetic data only: this test copy is not hosted in KSA.</small></p>"""
    return (f"<!DOCTYPE html><meta charset=utf-8><meta name=viewport content='width=device-width'><body style='font-family:system-ui;margin:2rem'>"
            f"<h1>Marsa portal (spike)</h1><p>Signed in as {user} · <a href='{PORTAL}/'>switch user</a></p><ul>{''.join(li)}</ul>{form}"
            f"<p><a href={PORTAL}/audit>audit log</a></p>")


@app.post("/portal/upload")
async def portal_upload(request: Request, file: UploadFile = File(...), app_id: str = Form(""), scope: str = Form("shared")):
    user = portal_user(request)
    content = await file.read()
    if len(content) > 20 * 1024 * 1024:
        raise HTTPException(413, "over the 20 MB upload limit")
    if app_id:
        a = get_app(app_id)
        if not a or a["owner"] != user:
            raise HTTPException(403, "not your app")
        cfg = {k: v for k, v in a.items() if k not in ("id", "name", "owner")}
        name = a["name"]
    else:
        app_id = os.urandom(6).hex()
        name = file.filename or "upload"
        cfg = {"scope": scope if scope in ("shared", "viewer") else "shared", "write_rule": "editors",
               "viewers": ["carol", "bob"], "editors": ["carol"], "rev": 0}
    cfg["rev"] = int(cfg.get("rev", 0)) + 1
    fname = file.filename or "index.html"
    with db() as d:
        d.upsert("originals", ["app", "filename", "content", "rev"], ["app"], (app_id, fname, content, cfg["rev"]))
    save_app(app_id, name, user, cfg)
    version = pub.publish(DATA, app_id, fname, content)
    (DATA / "published" / app_id / ".rev").write_text(str(cfg["rev"]))
    audit(user, app_id, "publish", version)
    origin = origin_of(request) if SINGLE else APPS_ORIGIN
    return JSONResponse({"app_id": app_id, "version": version, "link": f"{origin}/a/{app_id}/"})


@app.get("/portal/apps/{app_id}/export")
def portal_export(app_id: str, request: Request):
    """FR-30 / FR-33: owner exports app data; per-viewer apps give one entry per viewer."""
    user = portal_user(request)
    a = get_app(app_id)
    if not a or a["owner"] != user:
        raise HTTPException(403)
    out: dict = {}
    with db() as d:
        for r in d.x("select scope, key, value from app_data where app=?", (app_id,)).fetchall():
            out.setdefault(r["scope"] or "_shared", {})[r["key"]] = json.loads(r["value"])
    audit(user, app_id, "export")
    return JSONResponse(out)


@app.get("/portal/audit", response_class=PlainTextResponse)
def portal_audit(request: Request):
    portal_user(request)
    with db() as d:
        rows = d.x("select * from audit order by at desc limit 200").fetchall()
    return "\n".join(f"{time.strftime('%H:%M:%S', time.gmtime(r['at']))}Z {r['who']:6} {r['app']:12} {r['event']} {r['detail']}" for r in rows)


# Test hooks (spike only). Off on the hosted copy unless MARSA_TEST_HOOKS=1.
if os.environ.get("MARSA_TEST_HOOKS", "0" if ON_VERCEL else "1") == "1":
    @app.get("/portal/_test/expired-ticket")
    def test_expired_ticket(app_id: str, user: str):
        """A genuine ticket whose idle time has run out."""
        return {"ticket": tickets.issue(app_id, user, False, now=time.time() - tickets.IDLE_SECONDS - 60)}

    @app.get("/portal/_test/audit")
    def test_audit():
        with db() as d:
            return [dict(r) for r in d.x("select * from audit order by at").fetchall()]

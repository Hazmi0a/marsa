"""ASGI entry point: uvicorn marsa.main:app

MARSA_ROLE picks what this container serves (same image, HD-13):
  api        portal API + apps-domain open flow, tickets and store API
  appserver  published app files only (behind Nginx)
  all        both (development and small installs)
"""
from __future__ import annotations

import json
import logging
import sys
import time

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from . import __version__, db, tickets
from .config import get_config

cfg = get_config()
logging.basicConfig(level=logging.INFO, stream=sys.stdout, format="%(message)s")
access = logging.getLogger("marsa.access")

app = FastAPI(
    title="Project Marsa platform API",
    version=__version__,
    description="Portal API (Bearer tokens from Keycloak) and the apps-domain store API (access tickets). "
                "One versioned contract for every client's portal front end (03 HD-05, 02 NFR-22).",
    docs_url="/api/docs" if cfg.test_hooks else None, redoc_url=None, openapi_url="/api/v1/openapi.json",
)


@app.middleware("http")
async def access_log(request: Request, call_next):
    """One JSON line per request, tickets masked (S-5); no query strings (they can carry an old ticket)."""
    start = time.perf_counter()
    response = await call_next(request)
    if request.url.path not in ("/healthz",):
        access.info(json.dumps({"type": "marsa.access", "method": request.method,
                                "path": tickets.mask(request.url.path), "status": response.status_code,
                                "ms": round((time.perf_counter() - start) * 1000, 1)}))
    return response


@app.get("/healthz", include_in_schema=False)
def healthz():
    db.one("select 1")
    return {"ok": True, "version": __version__, "role": cfg.role}


if cfg.role in ("api", "all"):
    from . import apps_routes, portal_routes
    app.include_router(portal_routes.router)
    app.include_router(apps_routes.router, include_in_schema=True, tags=["apps domain"])

if cfg.role in ("appserver", "all"):
    from . import appserver
    app.include_router(appserver.router, include_in_schema=False)

if cfg.test_hooks:
    from . import testhooks
    app.include_router(testhooks.router, include_in_schema=False)


@app.on_event("startup")
def startup():
    if cfg.role in ("api", "all") and cfg.secret == "dev-only-secret-change-me" and not cfg.test_hooks:
        logging.getLogger("marsa").warning("MARSA_SECRET is not set: development only")
    if cfg.role in ("api", "all"):
        db.migrate()


@app.on_event("shutdown")
def shutdown():
    db.close()


@app.exception_handler(Exception)
async def unhandled(request: Request, exc: Exception):
    logging.getLogger("marsa").exception("unhandled error on %s", tickets.mask(request.url.path))
    return JSONResponse({"detail": "Internal error"}, status_code=500)

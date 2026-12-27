"""App server (03 Components): streams published app files from object storage.

Read-only. Reached only from Nginx after the ticket check (auth_request), at
/internal/files/<app>/<version>/<path>. Nginx adds the sandbox, CSP and other
headers and caches the response by version (a version never changes).
"""
from __future__ import annotations

import mimetypes
import re

from fastapi import APIRouter
from fastapi.responses import Response

from .objects import PUBLISHED, store

router = APIRouter()
_SEG = re.compile(r"^[a-z0-9]{8,40}$")
_VER = re.compile(r"^v[0-9a-f]{16}$")

mimetypes.add_type("text/javascript", ".mjs")
mimetypes.add_type("application/json", ".geojson")
mimetypes.add_type("font/woff2", ".woff2")
mimetypes.add_type("image/avif", ".avif")


def content_type(path: str) -> str:
    t = mimetypes.guess_type(path)[0] or "application/octet-stream"
    if t.startswith("text/") or t in ("application/json", "image/svg+xml", "text/javascript"):
        t += "; charset=utf-8"
    return t


@router.get("/internal/files/{app_id}/{version}/{path:path}")
def app_file(app_id: str, version: str, path: str):
    if not _SEG.match(app_id) or not _VER.match(version) or ".." in path.split("/"):
        return Response(status_code=404)
    if path == "" or path.endswith("/"):
        path += "index.html"
    data = store().get(PUBLISHED, f"{app_id}/{version}/{path}")
    if data is None and "." not in path.rsplit("/", 1)[-1]:
        path = path.rstrip("/") + "/index.html"
        data = store().get(PUBLISHED, f"{app_id}/{version}/{path}")
    if data is None:
        return Response(status_code=404)
    return Response(data, media_type=content_type(path), headers={"Cache-Control": "private, no-cache"})

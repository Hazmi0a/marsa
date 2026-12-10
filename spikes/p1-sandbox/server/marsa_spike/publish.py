"""Publish step of the scan-and-publish worker, reduced to what the spike needs.

- Keeps the uploaded original unchanged (quarantine copy).
- Unpacks a .html or .zip into a new version folder.
- In every .html file: removes any platform script already there (apps often
  save themselves as a new HTML file that is then re-uploaded), then inserts
  the storage script as the first element of <head>, before the app's scripts.
- Switches the app's `live` pointer (a symlink here; one DB row in the build),
  so the link never changes and rollback is the same switch back.
"""
from __future__ import annotations

import io
import os
import re
import shutil
import time
import zipfile
from pathlib import Path, PurePosixPath

MARKER = "data-marsa-platform"

# Any script tag we inserted earlier, by marker or by its src.
_EXISTING = re.compile(
    r"<script\b[^>]*(?:" + MARKER + r"|_marsa/storage\.js)[^>]*>\s*</script>\s*",
    re.IGNORECASE,
)
_HEAD = re.compile(r"<head\b[^>]*>", re.IGNORECASE)
_HTML = re.compile(r"<html\b[^>]*>", re.IGNORECASE)
_DOCTYPE = re.compile(r"<!doctype[^>]*>", re.IGNORECASE)


def script_tag(depth: int) -> str:
    # Relative src, so the ticket in the page URL is kept (HD-03).
    prefix = "../" * depth
    return f'<script src="{prefix}_marsa/storage.js" {MARKER}></script>'


def strip_platform_script(html: str) -> str:
    return _EXISTING.sub("", html)


def insert_platform_script(html: str, depth: int = 0) -> str:
    html = strip_platform_script(html)
    tag = script_tag(depth)
    m = _HEAD.search(html)
    if m:
        return html[: m.end()] + tag + html[m.end():]
    m = _HTML.search(html) or _DOCTYPE.search(html)
    if m:
        return html[: m.end()] + "<head>" + tag + "</head>" + html[m.end():]
    return tag + html


def _safe_members(z: zipfile.ZipFile):
    for info in z.infolist():
        p = PurePosixPath(info.filename)
        if info.is_dir() or p.is_absolute() or ".." in p.parts:
            continue
        yield info, p


def publish(root: Path, app_id: str, filename: str, content: bytes) -> str:
    """Write a new version and make it live. Returns the version id."""
    app_dir = root / "published" / app_id
    version = time.strftime("v%Y%m%d%H%M%S") + f"{time.time_ns() % 1000:03d}"
    vdir = app_dir / version
    vdir.mkdir(parents=True)

    qdir = root / "quarantine" / app_id
    qdir.mkdir(parents=True, exist_ok=True)
    (qdir / f"{version}-{Path(filename).name}").write_bytes(content)

    if filename.lower().endswith(".zip"):
        with zipfile.ZipFile(io.BytesIO(content)) as z:
            for info, p in _safe_members(z):
                dest = vdir.joinpath(*p.parts)
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(z.read(info))
    else:
        (vdir / "index.html").write_bytes(content)

    for f in vdir.rglob("*.html"):
        depth = len(f.relative_to(vdir).parts) - 1
        text = f.read_text(encoding="utf-8", errors="surrogateescape")
        f.write_text(insert_platform_script(text, depth), encoding="utf-8", errors="surrogateescape")

    live = app_dir / "live"
    tmp = app_dir / ".live-tmp"
    if tmp.is_symlink() or tmp.exists():
        tmp.unlink()
    os.symlink(version, tmp)
    os.replace(tmp, live)  # atomic pointer switch
    return version


def publish_dir(root: Path, app_id: str, src: Path, transform=None) -> str:
    """Seed helper: zip a test-app folder (or take its index.html) and publish it.
    `transform` rewrites text files first (points test apps at this deployment's hosts)."""
    files = [p for p in src.rglob("*") if p.is_file()]

    def read(p: Path) -> bytes:
        if transform and p.suffix in (".html", ".js", ".css"):
            return transform(p.read_text(encoding="utf-8")).encode("utf-8")
        return p.read_bytes()

    if len(files) == 1 and files[0].name.endswith(".html"):
        return publish(root, app_id, files[0].name, read(files[0]))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for p in files:
            z.writestr(p.relative_to(src).as_posix(), read(p))
    return publish(root, app_id, "app.zip", buf.getvalue())


def remove_app(root: Path, app_id: str) -> None:
    shutil.rmtree(root / "published" / app_id, ignore_errors=True)

"""Unpack an upload (.html or .zip) and prepare the served copy (FR-02, HD-04, S-4).

- Only static files run: HTML, CSS, JS, images, fonts, media and data files.
  Anything else (server-side code, executables) rejects the upload with a reason.
- Zip safety: no absolute paths or "..", bounded file count and unpacked size.
- In every .html file of the served copy: remove any platform script already
  there (apps often save themselves as a new HTML file that is re-uploaded),
  then insert the storage script as the first element of <head>, with a
  relative path that keeps the ticket in the URL.
"""
from __future__ import annotations

import io
import re
import zipfile
from pathlib import PurePosixPath

ALLOWED = {
    # pages and code that runs in the browser
    ".html", ".htm", ".css", ".js", ".mjs", ".map",
    # data
    ".json", ".csv", ".tsv", ".txt", ".xml", ".md", ".xlsx", ".xls", ".geojson", ".pdf",
    # images
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".ico", ".bmp", ".avif",
    # fonts
    ".woff", ".woff2", ".ttf", ".otf", ".eot",
    # media
    ".mp3", ".mp4", ".webm", ".ogg", ".wav",
}
IGNORED_PREFIXES = ("__MACOSX/",)
IGNORED_NAMES = {".DS_Store", "Thumbs.db", "desktop.ini"}
MAX_FILES = 2000
MAX_UNPACKED = 200 * 1024 * 1024

MARKER = "data-marsa-platform"
_EXISTING = re.compile(r"<script\b[^>]*(?:" + MARKER + r"|_marsa/storage\.js)[^>]*>\s*</script>\s*", re.I)
_HEAD = re.compile(r"<head\b[^>]*>", re.I)
_HTML = re.compile(r"<html\b[^>]*>", re.I)
_DOCTYPE = re.compile(r"<!doctype[^>]*>", re.I)


class InvalidUpload(Exception):
    def __init__(self, reasons: list[str]):
        super().__init__("; ".join(reasons))
        self.reasons = reasons


def is_html(path: str) -> bool:
    return path.lower().endswith((".html", ".htm"))


def unpack(filename: str, content: bytes) -> dict[str, bytes]:
    """Return {relative path: bytes}. Raises InvalidUpload with every reason found."""
    name = (filename or "").lower()
    if name.endswith((".html", ".htm")):
        return {"index.html": content}
    if not name.endswith(".zip"):
        raise InvalidUpload([f"Only one .html file or one .zip can be uploaded (got '{filename}')."])
    try:
        z = zipfile.ZipFile(io.BytesIO(content))
    except zipfile.BadZipFile:
        raise InvalidUpload(["The .zip file could not be opened."])
    files: dict[str, bytes] = {}
    reasons: list[str] = []
    total = 0
    infos = [i for i in z.infolist() if not i.is_dir()]
    if len(infos) > MAX_FILES:
        raise InvalidUpload([f"The .zip holds {len(infos)} files; the limit is {MAX_FILES}."])
    for info in infos:
        raw = info.filename.replace("\\", "/")
        p = PurePosixPath(raw)
        if raw.startswith(IGNORED_PREFIXES) or p.name in IGNORED_NAMES:
            continue
        if p.is_absolute() or ".." in p.parts:
            reasons.append(f"{raw}: paths outside the app folder are not allowed.")
            continue
        if p.suffix.lower() not in ALLOWED:
            reasons.append(f"{raw}: file type '{p.suffix or '(none)'}' is not allowed (only static HTML, CSS, JS, "
                           "images, fonts, media and data files run on the platform).")
            continue
        total += info.file_size
        if total > MAX_UNPACKED:
            raise InvalidUpload(["The unpacked .zip is too large."])
        files[p.as_posix()] = z.read(info)
    if reasons:
        raise InvalidUpload(reasons)
    if not files:
        raise InvalidUpload(["The .zip is empty."])
    files = _strip_single_root(files)
    if "index.html" not in files:
        htmls = sorted(k for k in files if is_html(k) and "/" not in k)
        if len(htmls) == 1:
            files["index.html"] = files.pop(htmls[0])
        else:
            raise InvalidUpload(["The .zip needs an index.html at its top level."])
    return files


def _strip_single_root(files: dict[str, bytes]) -> dict[str, bytes]:
    """A zip of a folder puts everything under 'folder/'; serve it from the top."""
    tops = {k.split("/", 1)[0] for k in files}
    if len(tops) == 1 and all("/" in k for k in files):
        root = tops.pop() + "/"
        return {k[len(root):]: v for k, v in files.items()}
    return files


def script_tag(depth: int) -> str:
    return f'<script src="{"../" * depth}_marsa/storage.js" {MARKER}></script>'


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


def decode_text(b: bytes) -> str:
    """Text as the browser will read it: a byte-order mark decides, otherwise UTF-8."""
    if b.startswith((b"\xff\xfe", b"\xfe\xff")):
        return b.decode("utf-16", errors="replace")
    if b.startswith(b"\xef\xbb\xbf"):
        b = b[3:]
    return b.decode("utf-8", errors="surrogateescape")


def served_copy(files: dict[str, bytes]) -> dict[str, bytes]:
    out: dict[str, bytes] = {}
    for path, data in files.items():
        if is_html(path):
            depth = path.count("/")
            out[path] = insert_platform_script(decode_text(data), depth).encode("utf-8", errors="surrogateescape")
        else:
            out[path] = data
    return out

"""Upload scan (FR-06, FR-07, FR-08, FR-31, FR-02 links).

Findings name the file and line, never the personal data itself (values are masked).
Categories:
  personal_data  Saudi ID / Iqama (checksum), phone, email, IBAN, name-like tables  (FR-06)
  outside_call   calls to other servers; pass only for allowlisted hosts under the fixed-address rule (FR-07)
  unsafe_code    patterns the sandbox blocks or that try to break out of it (FR-08)
  storage        browser storage the platform cannot redirect (FR-31)
  link           root-relative links to the app's own files, which break under /a/<id>/ (FR-02)
  not_scanned    embedded images and binary files the scan cannot read (FR-06)

Which categories send an upload to the data owner is an admin setting
(`review_categories`, default personal data only); the rest are shown to the
owner as "will not work here" warnings.
"""
from __future__ import annotations

import io
import re
import zipfile
from collections import Counter
from urllib.parse import urlsplit

TEXT_EXT = (".html", ".htm", ".js", ".mjs", ".css", ".json", ".csv", ".tsv", ".txt", ".xml", ".md", ".svg", ".geojson")
IMAGE_EXT = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".avif", ".ico")
MAX_PER_RULE = 20

# Arabic-Indic and Eastern Arabic-Indic digits -> ASCII (one char to one char, so offsets stay valid).
_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")

_ID = re.compile(r"(?<![\d])([12]\d{9})(?![\d])")
_PHONE = re.compile(r"(?<![\d+])((?:\+966|00966|0)5\d{8})(?![\d])")
_EMAIL = re.compile(r"(?<![\w.+-])([A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,24})(?![\w-])")
_IBAN = re.compile(r"\b(SA\d{2}(?:\s?[0-9A-Z]{4}){5})\b")
_NAME_KEY = re.compile(
    r"""["']?\b(name|full_?name|employee_?name|employee|staff_?name|person|first_?name|last_?name)\b["']?\s*:"""
    r"""|["']?(الاسم|اسم الموظف|الموظف|اسم)["']?\s*:""", re.I)
_EMAIL_IGNORE = ("example.com", "example.org", "example.sa", "domain.com", "email.com", "test.com")

_URL_ATTR = re.compile(r"""<(script|link|img|iframe|form|audio|video|source|object|embed|track|input)\b[^>]*?\s(src|href|action|data|poster)\s*=\s*["']?([^"'\s>]+)""", re.I)
_CSS_URL = re.compile(r"""(?:url\(\s*["']?|@import\s+["'])((?:https?:)?//[^"')\s]+)""", re.I)
_FETCH = re.compile(r"""\b(fetch|axios(?:\.get|\.post)?|\$\.(?:get|post|ajax|getJSON)|navigator\.sendBeacon|new\s+(?:WebSocket|EventSource))\s*\(\s*(["'`])((?:https?:|wss?:)?//[^"'`]*)\2(\s*[,)])""")
_XHR = re.compile(r"""\.open\(\s*["'](\w+)["']\s*,\s*(["'`])((?:https?:)?//[^"'`]*)\2""")
_ABS_LITERAL = re.compile(r"""(["'`])((?:https?:)?//[A-Za-z0-9.-]+\.[A-Za-z]{2,}[^"'`\s]*)\1""")
_SIGNIN = re.compile(r"login\.microsoftonline\.com|accounts\.google\.com|msal(?:-browser)?|gapi\.auth|oauth2/v2\.0/authorize", re.I)
_ROOT_REL = re.compile(r"""\s(src|href)\s*=\s*["'](/(?!/)[^"']*)["']""", re.I)

UNSAFE = [
    ("top_navigation", re.compile(r"\b(?:window\.)?top\.location|\bparent\.location|\bwindow\.top\b"),
     "Tries to change the top window; blocked by the sandbox."),
    ("popup", re.compile(r"\bwindow\.open\s*\("), "Opens a pop-up window; blocked by the sandbox."),
    ("eval", re.compile(r"(?<![\w.])eval\s*\(|\bnew\s+Function\s*\("), "Runs text as code (eval); blocked by the app CSP."),
    ("iframe", re.compile(r"<iframe\b", re.I), "Embeds another page in a frame; blocked by the app CSP."),
    ("service_worker", re.compile(r"navigator\.serviceWorker"), "Registers a service worker; not available in the sandbox."),
]
STORAGE = [
    ("indexeddb", re.compile(r"\bindexedDB\b"), "Uses IndexedDB, which the platform hides; the app should fall back to browser storage."),
    ("cache_api", re.compile(r"\bcaches\.open\b"), "Uses the Cache API, which is not redirected to the platform store."),
    ("file_handles", re.compile(r"\bshow(?:Open|Save)FilePicker|showDirectoryPicker"), "Uses file handles; hidden, so the app falls back to the normal file picker."),
]


def _line(text: str, pos: int) -> int:
    return text.count("\n", 0, pos) + 1


def mask(v: str) -> str:
    v = v.strip()
    if len(v) <= 4:
        return "•" * len(v)
    return v[:2] + "•" * (len(v) - 4) + v[-2:]


def luhn_ok(digits: str) -> bool:
    total = 0
    for i, ch in enumerate(digits):
        d = int(ch)
        if i % 2 == 0:
            d *= 2
            d = d // 10 + d % 10
        total += d
    return total % 10 == 0


def host_allowed(url: str, allowlist: list[str]) -> bool:
    try:
        u = urlsplit(url if not url.startswith("//") else "https:" + url)
    except ValueError:
        return False
    for entry in allowlist:
        e = urlsplit(entry if "://" in entry else "https://" + entry)
        if u.hostname and e.hostname and u.hostname.lower() == e.hostname.lower():
            if not e.scheme or e.scheme == u.scheme or (u.scheme == "https" and e.scheme == "https"):
                return True
    return False


class Scanner:
    def __init__(self, allowlist: list[str], platform_hosts: list[str]):
        self.allowlist = allowlist
        self.platform_hosts = {h.lower() for h in platform_hosts if h}
        self.findings: list[dict] = []
        self._counts: Counter = Counter()

    def add(self, category: str, rule: str, file: str, line: int | None, detail: str, **extra) -> None:
        key = (category, rule, file)
        self._counts[key] += 1
        if self._counts[key] > MAX_PER_RULE:
            return
        self.findings.append({"category": category, "rule": rule, "file": file, "line": line, "detail": detail, **extra})

    # ------------------------------------------------------------------ personal data
    def personal_data(self, path: str, text: str) -> None:
        t = text.translate(_DIGITS)
        for m in _ID.finditer(t):
            if luhn_ok(m.group(1)):
                self.add("personal_data", "saudi_id", path, _line(t, m.start()), f"Saudi ID or Iqama number {mask(m.group(1))}")
        for m in _PHONE.finditer(t):
            self.add("personal_data", "phone", path, _line(t, m.start()), f"Mobile number {mask(m.group(1))}")
        for m in _EMAIL.finditer(t):
            addr = m.group(1)
            dom = addr.rsplit("@", 1)[1].lower()
            if dom.endswith(_EMAIL_IGNORE) or re.search(r"\.(png|jpe?g|gif|svg|webp)$", dom):
                continue
            self.add("personal_data", "email", path, _line(t, m.start()), f"Email address {mask(addr)}")
        for m in _IBAN.finditer(t):
            self.add("personal_data", "iban", path, _line(t, m.start()), f"IBAN {mask(m.group(1))}")
        keys = Counter()
        first: dict[str, int] = {}
        for m in _NAME_KEY.finditer(t):
            k = (m.group(1) or m.group(2)).lower()
            keys[k] += 1
            first.setdefault(k, m.start())
        for k, n in keys.items():
            if n >= 5:
                self.add("personal_data", "name_table", path, _line(t, first[k]),
                         f"Embedded table with a name-like field '{k}' ({n} rows)")
        if path.lower().endswith((".csv", ".tsv")):
            header = t.splitlines()[0] if t else ""
            if re.search(r"name|employee|staff|الاسم|اسم", header, re.I) and t.count("\n") >= 3:
                self.add("personal_data", "name_table", path, 1, f"Data file with a name-like column ({t.count(chr(10))} rows)")

    # ------------------------------------------------------------------ outside calls
    def _outside(self, path: str, text: str, pos: int, url: str, how: str, fixed: bool, reason: str = "") -> None:
        full = "https:" + url if url.startswith("//") else url
        host = (urlsplit(full).hostname or "").lower()
        if host in self.platform_hosts:
            return
        allowed = host_allowed(full, self.allowlist)
        passes = allowed and fixed
        if passes:
            detail = f"{how} to {host}: allowed (on the allowlist, fixed address)"
        elif not allowed:
            detail = f"{how} to {host}: will not work here (host is not on the allowlist)"
        else:
            detail = f"{how} to {host}: will not work here ({reason or 'address is not fixed'})"
        self.add("outside_call", how.lower().replace(" ", "_"), path, _line(text, pos), detail, host=host, passes=passes)

    def outside_calls(self, path: str, text: str) -> None:
        low = path.lower()
        if low.endswith((".html", ".htm", ".svg")):
            for m in _URL_ATTR.finditer(text):
                url = m.group(3)
                if url.startswith(("http://", "https://", "//")):
                    tag = m.group(1).lower()
                    how = {"form": "Form post", "iframe": "Frame", "script": "Script", "link": "Stylesheet"}.get(tag, "Load")
                    self._outside(path, text, m.start(), url, how, fixed=(tag != "form"),
                                  reason="forms send data to the outside host")
        if low.endswith((".html", ".htm", ".css", ".svg")):
            for m in _CSS_URL.finditer(text):
                self._outside(path, text, m.start(), m.group(1), "Style load", fixed=True)
        if low.endswith((".html", ".htm", ".js", ".mjs")):
            seen: set[int] = set()
            for m in _FETCH.finditer(text):
                fn, url, tail = m.group(1), m.group(3), m.group(4)
                seen.add(m.start(3))
                after = text[m.end(): m.end() + 300]
                fixed, reason = True, ""
                if "${" in url:
                    fixed, reason = False, "address is built from app data"
                elif re.match(r"\s*\+", text[m.end(3) + 1: m.end(3) + 4]):
                    fixed, reason = False, "address is built from app data"
                elif tail.strip() == "," and re.search(r"method\s*:\s*['\"](?!GET)", after[:200], re.I):
                    fixed, reason = False, "sends data (not a GET)"
                elif tail.strip() == "," and re.search(r"\bbody\s*:", after[:200]):
                    fixed, reason = False, "sends a body"
                elif "post" in fn.lower() or "sendBeacon" in fn or "WebSocket" in fn or "EventSource" in fn:
                    fixed, reason = False, "sends data or keeps a live connection"
                self._outside(path, text, m.start(), url, "Network call", fixed, reason)
            for m in _XHR.finditer(text):
                seen.add(m.start(3))
                method, url = m.group(1).upper(), m.group(3)
                fixed = method == "GET" and "${" not in url
                self._outside(path, text, m.start(), url, "Network call", fixed, "sends data (not a GET)" if method != "GET" else "")
            if _SIGNIN.search(text):
                mm = _SIGNIN.search(text)
                self.add("outside_call", "sign_in", path, _line(text, mm.start()),
                         "Uses an outside sign-in flow: will not work here (sign-in is done by the platform)", passes=False)

    # ------------------------------------------------------------------ code patterns
    def code_patterns(self, path: str, text: str) -> None:
        if not path.lower().endswith((".html", ".htm", ".js", ".mjs")):
            return
        for rule, rx, msg in UNSAFE:
            for m in rx.finditer(text):
                self.add("unsafe_code", rule, path, _line(text, m.start()), msg)
        for rule, rx, msg in STORAGE:
            for m in rx.finditer(text):
                self.add("storage", rule, path, _line(text, m.start()), msg)
        if path.lower().endswith((".html", ".htm")):
            for m in _ROOT_REL.finditer(text):
                self.add("link", "root_relative", path, _line(text, m.start()),
                         f"Link '{m.group(2)[:60]}' starts with '/', so it will not find the app's own file; use a relative link")

    # ------------------------------------------------------------------ binaries
    def xlsx(self, path: str, data: bytes) -> None:
        try:
            z = zipfile.ZipFile(io.BytesIO(data))
            parts = [n for n in z.namelist() if n.startswith("xl/") and n.endswith(".xml")
                     and ("sharedStrings" in n or "/worksheets/" in n)]
            for n in parts[:50]:
                text = re.sub(r"<[^>]+>", " ", z.read(n).decode("utf-8", "ignore"))
                self.personal_data(f"{path} ({n.rsplit('/', 1)[-1]})", text)
        except zipfile.BadZipFile:
            self.add("not_scanned", "binary", path, None, "Spreadsheet could not be read")

    def run(self, files: dict[str, bytes]) -> list[dict]:
        for path, data in sorted(files.items()):
            low = path.lower()
            if low.endswith(TEXT_EXT):
                text = data.decode("utf-8", errors="replace")
                self.personal_data(path, text)
                self.outside_calls(path, text)
                self.code_patterns(path, text)
                n = len(re.findall(r"data:image/[a-z+]+;base64,", text))
                if n:
                    self.add("not_scanned", "embedded_image", path, None, f"{n} embedded image(s) not scanned")
            elif low.endswith(".xlsx"):
                self.xlsx(path, data)
            elif low.endswith(IMAGE_EXT) or low.endswith((".pdf", ".xls")):
                self.add("not_scanned", "binary", path, None, "Image or binary file not scanned")
        # Add totals where a rule hit its cap.
        for (cat, rule, file), n in self._counts.items():
            if n > MAX_PER_RULE:
                self.findings.append({"category": cat, "rule": rule, "file": file, "line": None,
                                      "detail": f"… and {n - MAX_PER_RULE} more of the same"})
        return self.findings


def scan(files: dict[str, bytes], allowlist: list[str], platform_hosts: list[str]) -> list[dict]:
    return Scanner(allowlist, platform_hosts).run(files)


def summarize(findings: list[dict], owner_says_personal: bool, review_categories: list[str]) -> dict:
    by_cat = Counter(f["category"] for f in findings)
    failing_outside = sum(1 for f in findings if f["category"] == "outside_call" and not f.get("passes"))
    blocking = {c: n for c, n in by_cat.items() if c in review_categories and n}
    if "outside_call" in blocking:
        blocking["outside_call"] = failing_outside
        if not failing_outside:
            blocking.pop("outside_call")
    reasons = [f"{n} {c.replace('_', ' ')} finding(s)" for c, n in blocking.items()]
    if owner_says_personal:
        reasons.insert(0, "the owner says the app holds personal data")
    return {"counts": dict(by_cat), "outside_calls_failing": failing_outside,
            "needs_review": bool(reasons), "review_reasons": reasons}

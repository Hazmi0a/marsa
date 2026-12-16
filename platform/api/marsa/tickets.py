"""Access tickets (HD-03), proven in the P1 spike.

A ticket is a short signed token in the URL path:  /a/<app-id>/t/<ticket>/<file>
Sandboxed app pages have an opaque origin and send no usable cookies with their
own requests, so the ticket ties every file and store call back to the access
check made at open.

Format: base64url(json payload) "." base64url(hmac-sha256)[:22]
Payload:
  a    app id            u   username            w   may write (FR-28)
  g    viewer-list groups that matched at open (re-checked on every call)
  tab  tab id for the per-tab sessionStorage store (HD-12, S-8)
  exp  idle expiry, slides on renewal (S-2)       max absolute expiry, never extended

Defaults: 15 min idle, 10 h max (admin settings, NFR-19).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from dataclasses import dataclass, field

from .config import get_config


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def _unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


@dataclass
class Ticket:
    app: str
    user: str
    write: bool
    exp: int
    max: int
    groups: list[str] = field(default_factory=list)
    tab: str = ""


def _key() -> bytes:
    return hashlib.sha256(b"marsa-ticket:" + get_config().secret.encode()).digest()


def _sign(body: str) -> str:
    return _b64(hmac.new(_key(), body.encode(), hashlib.sha256).digest())[:22]


def _encode(p: dict) -> str:
    body = _b64(json.dumps(p, separators=(",", ":")).encode())
    return f"{body}.{_sign(body)}"


def new_tab_id() -> str:
    return secrets.token_urlsafe(9)


def issue(app: str, user: str, write: bool, groups: list[str], idle_s: int, max_s: int,
          tab: str | None = None, now: float | None = None) -> str:
    now = int(now or time.time())
    return _encode({"a": app, "u": user, "w": int(write), "g": groups, "tab": tab or new_tab_id(),
                    "exp": now + idle_s, "max": now + max_s})


def decode(token: str, app: str, allow_expired: bool = False, now: float | None = None) -> Ticket | None:
    """Return the ticket if it is genuine and for this app (and unexpired unless allow_expired)."""
    now = now or time.time()
    try:
        body, sig = token.split(".", 1)
        if not hmac.compare_digest(sig, _sign(body)):
            return None
        p = json.loads(_unb64(body))
    except Exception:
        return None
    if p.get("a") != app:
        return None
    if not allow_expired and (now > p["exp"] or now > p["max"]):
        return None
    return Ticket(app=p["a"], user=p["u"], write=bool(p["w"]), exp=p["exp"], max=p["max"],
                  groups=list(p.get("g") or []), tab=str(p.get("tab") or ""))


def verify(token: str, app: str, now: float | None = None) -> Ticket | None:
    return decode(token, app, allow_expired=False, now=now)


def renew(t: Ticket, idle_s: int, now: float | None = None) -> str:
    """Slide the idle expiry forward, capped by the absolute maximum."""
    now = int(now or time.time())
    return _encode({"a": t.app, "u": t.user, "w": int(t.write), "g": t.groups, "tab": t.tab,
                    "exp": min(now + idle_s, t.max), "max": t.max})


def mask(text: str) -> str:
    """Mask tickets in anything that might be logged (S-5)."""
    import re
    return re.sub(r"(/a/[^/]+/t/)[^/?#\s]+", r"\1***", text)

"""Access tickets (HD-03).

A ticket is a short signed token placed in the URL path:
    /a/<app-id>/t/<ticket>/<file>
Sandboxed app pages have an opaque origin and send no usable cookies with
their own requests, so the ticket is what ties every file and store call back
to the access check made at open.

Format: base64url(json payload) "." base64url(hmac-sha256)[:22]
Payload: a = app id, u = user, w = may write, exp = idle expiry (epoch s),
         max = absolute expiry (epoch s, never extended).

Renewal slides `exp` forward (idle timeout) but never past `max`
(maximum session), mirroring the Keycloak idle / max session limits (NFR-19).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import time
from dataclasses import dataclass

SECRET = os.environ.get("MARSA_TICKET_SECRET", "spike-only-secret-change-me").encode()
# Working defaults (settings, confirmed by the pilot before P3).
IDLE_SECONDS = int(os.environ.get("MARSA_TICKET_IDLE", "900"))      # 15 min
MAX_SECONDS = int(os.environ.get("MARSA_TICKET_MAX", "36000"))      # 10 h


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


def _sign(body: str) -> str:
    return _b64(hmac.new(SECRET, body.encode(), hashlib.sha256).digest())[:22]


def issue(app: str, user: str, write: bool, now: float | None = None) -> str:
    now = int(now or time.time())
    payload = {"a": app, "u": user, "w": int(write), "exp": now + IDLE_SECONDS, "max": now + MAX_SECONDS}
    body = _b64(json.dumps(payload, separators=(",", ":")).encode())
    return f"{body}.{_sign(body)}"


def verify(token: str, app: str, now: float | None = None) -> Ticket | None:
    """Return the ticket if it is genuine, unexpired and for this app."""
    now = now or time.time()
    try:
        body, sig = token.split(".", 1)
        if not hmac.compare_digest(sig, _sign(body)):
            return None
        p = json.loads(_unb64(body))
    except Exception:
        return None
    if p.get("a") != app or now > p["exp"] or now > p["max"]:
        return None
    return Ticket(app=p["a"], user=p["u"], write=bool(p["w"]), exp=p["exp"], max=p["max"])


def renew(t: Ticket, now: float | None = None) -> str:
    """Slide the idle expiry forward, capped by the absolute maximum."""
    now = int(now or time.time())
    payload = {"a": t.app, "u": t.user, "w": int(t.write), "exp": min(now + IDLE_SECONDS, t.max), "max": t.max}
    body = _b64(json.dumps(payload, separators=(",", ":")).encode())
    return f"{body}.{_sign(body)}"

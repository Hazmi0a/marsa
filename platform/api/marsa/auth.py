"""Sign-in through Keycloak (FR-01, FR-11, NFR-05, NFR-22).

Portal: the front end signs in with OIDC + PKCE (client marsa-portal) and sends
the access token as a Bearer header; the API checks its signature, issuer,
expiry and authorised party on every call.

Apps domain: a separate confidential client (marsa-apps). The API runs the
authorisation-code flow itself and keeps the result in its own host-only,
HttpOnly session cookie that never leaves the apps domain (03 Identity and access).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import secrets
import time
from dataclasses import dataclass, field
from functools import lru_cache

import httpx
import jwt
from fastapi import HTTPException, Request

from .config import get_config

log = logging.getLogger("marsa.auth")

APPS_COOKIE = "marsa_apps_session"
STATE_COOKIE = "marsa_apps_state"


@dataclass
class User:
    username: str
    name: str = ""
    email: str = ""
    roles: list[str] = field(default_factory=list)
    groups: list[str] = field(default_factory=list)

    def has(self, role: str) -> bool:
        return role in self.roles

    @property
    def is_admin(self) -> bool:
        return self.has(get_config().role_admin)

    @property
    def is_auditor(self) -> bool:
        return self.has(get_config().role_auditor)

    @property
    def is_data_owner(self) -> bool:
        return self.has(get_config().role_data_owner)

    def public(self) -> dict:
        return {"username": self.username, "name": self.name or self.username, "email": self.email,
                "roles": self.roles, "groups": self.groups}


def _marsa_roles(claims: dict) -> list[str]:
    roles = set((claims.get("realm_access") or {}).get("roles") or [])
    for r in (claims.get("resource_access") or {}).values():
        roles.update(r.get("roles") or [])
    return sorted(r for r in roles if r.startswith("marsa-"))


def _groups(claims: dict) -> list[str]:
    return sorted({g.strip("/").split("/")[-1] for g in claims.get("groups") or [] if g})


def user_from_claims(claims: dict) -> User:
    return User(username=claims.get("preferred_username") or claims["sub"], name=claims.get("name", ""),
                email=claims.get("email", ""), roles=_marsa_roles(claims), groups=_groups(claims))


# ------------------------------------------------------------------- OIDC discovery
@lru_cache
def _jwks() -> jwt.PyJWKClient:
    return jwt.PyJWKClient(get_config().oidc_server_base + "/protocol/openid-connect/certs", cache_keys=True, lifespan=600)


def verify_token(token: str, client_id: str) -> dict:
    cfg = get_config()
    key = _jwks().get_signing_key_from_jwt(token).key
    claims = jwt.decode(token, key, algorithms=["RS256", "ES256", "PS256"], issuer=cfg.oidc_issuer,
                        options={"verify_aud": False, "require": ["exp", "iat", "iss"]}, leeway=30)
    if claims.get("azp") != client_id and client_id not in (claims.get("aud") or []):
        raise jwt.InvalidTokenError("token was not issued to this client")
    return claims


def portal_user(request: Request) -> User:
    """FastAPI dependency: the signed-in portal user (Bearer token)."""
    h = request.headers.get("authorization", "")
    if not h.lower().startswith("bearer "):
        raise HTTPException(401, "Sign in required", headers={"WWW-Authenticate": "Bearer"})
    try:
        claims = verify_token(h[7:].strip(), get_config().portal_client)
    except Exception:
        raise HTTPException(401, "Invalid or expired token", headers={"WWW-Authenticate": "Bearer"})
    u = user_from_claims(claims)
    cfg = get_config()
    request.state.user = u
    if cfg.publish_role and not (u.has(cfg.publish_role) or u.is_admin):
        request.state.can_publish = False
    else:
        request.state.can_publish = True
    return u


# ------------------------------------------------------------ accounts as they are now
class DirectoryUnavailable(Exception):
    """Keycloak could not be asked, and no recent answer is left."""


# If Keycloak stops answering, its last answer about an account counts for this long, then access is refused.
DIRECTORY_GRACE_S = 3600
_accounts: dict[str, tuple[float, list[str] | None]] = {}
_service: tuple[str, float] = ("", 0.0)


def service_get(path: str, **params):
    """GET from Keycloak's admin API as the marsa-apps service account (view-users)."""
    global _service
    cfg = get_config()
    base = cfg.oidc_server_base
    if _service[1] < time.time():
        r = httpx.post(base + "/protocol/openid-connect/token", timeout=5, data={
            "grant_type": "client_credentials", "client_id": cfg.apps_client, "client_secret": cfg.apps_client_secret})
        r.raise_for_status()
        t = r.json()
        _service = (t["access_token"], time.time() + int(t.get("expires_in", 60)) - 20)
    r = httpx.get(base.replace("/realms/", "/admin/realms/") + path, params=params, timeout=5,
                  headers={"Authorization": f"Bearer {_service[0]}"})
    if r.status_code == 401:
        _service = ("", 0.0)
    r.raise_for_status()
    return r.json()


def _read_account(username: str) -> list[str] | None:
    found = [x for x in service_get("/users", username=username, exact="true")
             if x["username"].lower() == username.lower()]
    if not found or not found[0].get("enabled"):
        return None
    return sorted({g["name"] for g in service_get(f"/users/{found[0]['id']}/groups", max=1000)})


def live_groups(username: str) -> list[str] | None:
    """The account's groups in Keycloak now, or None if it is disabled or gone (FR-12).

    Sessions and tickets last for hours, so the groups seen at sign-in are never used to decide access."""
    key, now = username.lower(), time.time()
    at, groups = _accounts.get(key, (0.0, None))
    if now - at < get_config().access_recheck_s:
        return groups
    try:
        groups = _read_account(username)
    except Exception as e:
        log.warning("Keycloak account check failed: %s", type(e).__name__)
        if now - at < DIRECTORY_GRACE_S:
            return groups
        raise DirectoryUnavailable from e
    if len(_accounts) > 10000:
        _accounts.clear()
    _accounts[key] = (now, groups)
    return groups


# --------------------------------------------------------------- signed cookies
def _sig_key(purpose: str) -> bytes:
    return hashlib.sha256(f"marsa-{purpose}:".encode() + get_config().secret.encode()).digest()


def sign(payload: dict, purpose: str) -> str:
    body = base64.urlsafe_b64encode(json.dumps(payload, separators=(",", ":")).encode()).rstrip(b"=").decode()
    sig = base64.urlsafe_b64encode(hmac.new(_sig_key(purpose), body.encode(), hashlib.sha256).digest()).rstrip(b"=").decode()
    return f"{body}.{sig}"


def unsign(value: str, purpose: str) -> dict | None:
    try:
        body, sig = value.split(".", 1)
        good = base64.urlsafe_b64encode(hmac.new(_sig_key(purpose), body.encode(), hashlib.sha256).digest()).rstrip(b"=").decode()
        if not hmac.compare_digest(sig, good):
            return None
        p = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
    except Exception:
        return None
    if p.get("exp", 0) < time.time():
        return None
    return p


def apps_user(request: Request) -> User | None:
    p = unsign(request.cookies.get(APPS_COOKIE, ""), "apps-session")
    if not p:
        return None
    return User(username=p["u"], name=p.get("n", ""), email=p.get("e", ""), roles=p.get("r", []), groups=p.get("g", []))


def apps_session_cookie(u: User, max_age_s: int) -> str:
    return sign({"u": u.username, "n": u.name, "e": u.email, "r": u.roles, "g": u.groups,
                 "exp": int(time.time()) + max_age_s}, "apps-session")


# -------------------------------------------------------- apps-domain OIDC flow
def apps_login_redirect(next_path: str) -> tuple[str, str]:
    """Return (Keycloak URL, state cookie value)."""
    cfg = get_config()
    state = secrets.token_urlsafe(16)
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    nonce = secrets.token_urlsafe(16)
    q = httpx.QueryParams({
        "client_id": cfg.apps_client, "response_type": "code", "scope": "openid profile email",
        "redirect_uri": cfg.apps_origin + "/_sso/callback", "state": state, "nonce": nonce,
        "code_challenge": challenge, "code_challenge_method": "S256",
    })
    cookie = sign({"s": state, "v": verifier, "n": nonce, "next": next_path, "exp": int(time.time()) + 600}, "apps-state")
    return f"{cfg.oidc_issuer}/protocol/openid-connect/auth?{q}", cookie


def apps_login_finish(code: str, state: str, state_cookie: str) -> tuple[User, str]:
    """Exchange the code; return (user, next path)."""
    cfg = get_config()
    st = unsign(state_cookie, "apps-state")
    if not st or not hmac.compare_digest(st["s"], state or ""):
        raise HTTPException(400, "Sign-in expired, please open the link again")
    r = httpx.post(cfg.oidc_server_base + "/protocol/openid-connect/token", timeout=10, data={
        "grant_type": "authorization_code", "code": code, "redirect_uri": cfg.apps_origin + "/_sso/callback",
        "client_id": cfg.apps_client, "client_secret": cfg.apps_client_secret, "code_verifier": st["v"],
    })
    if r.status_code != 200:
        raise HTTPException(502, "Sign-in failed at the identity provider")
    tok = r.json()
    id_claims = verify_token(tok["id_token"], cfg.apps_client)
    if id_claims.get("nonce") != st["n"]:
        raise HTTPException(400, "Sign-in nonce mismatch")
    access_claims = verify_token(tok["access_token"], cfg.apps_client)
    return user_from_claims({**id_claims, **access_claims}), st.get("next") or "/"

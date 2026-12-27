"""Settings from environment variables (HD-14 rule 2: no settings baked into images).

Values that the platform admin can change at run time (allowlist, upload
limit, ticket limits, privacy notice, which scan findings need a data-owner
review) live in the `settings` table instead; see marsa.settings.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from functools import lru_cache


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


@dataclass(frozen=True)
class Config:
    # Which parts of the platform this container runs: api | appserver | all.
    # The worker is a separate command (python -m marsa.worker), same image.
    role: str = field(default_factory=lambda: _env("MARSA_ROLE", "all"))

    database_url: str = field(default_factory=lambda: _env("MARSA_DATABASE_URL", "postgresql://marsa@localhost/marsa"))
    # Migrations run as the owner of the tables; the platform itself runs as a role that can only add
    # to the audit log (HD-06, NFR-07). Empty = one role for both (tests).
    migrate_database_url: str = field(default_factory=lambda: _env("MARSA_MIGRATE_DATABASE_URL", ""))
    app_db_role: str = field(default_factory=lambda: _env("MARSA_APP_DB_ROLE", ""))
    migrate_on_start: bool = field(default_factory=lambda: _env("MARSA_MIGRATE_ON_START", "1") == "1")
    db_pool_max: int = field(default_factory=lambda: int(_env("MARSA_DB_POOL_MAX", "10")))

    # Browser-facing origins (HD-01: two domains).
    portal_origin: str = field(default_factory=lambda: _env("MARSA_PORTAL_ORIGIN", "http://portal.localhost:8080"))
    apps_origin: str = field(default_factory=lambda: _env("MARSA_APPS_ORIGIN", "http://apps.localhost:8080"))

    # Signs access tickets and the apps-domain session cookie. The API refuses to start without a real one.
    secret: str = field(default_factory=lambda: _env("MARSA_SECRET", "dev-only-secret-change-me"))

    # Keycloak (OIDC). Issuer = the URL browsers see; internal URL = how containers reach it.
    oidc_issuer: str = field(default_factory=lambda: _env("MARSA_OIDC_ISSUER", "http://portal.localhost:8080/auth/realms/marsa"))
    oidc_internal: str = field(default_factory=lambda: _env("MARSA_OIDC_INTERNAL_URL", ""))
    portal_client: str = field(default_factory=lambda: _env("MARSA_OIDC_PORTAL_CLIENT", "marsa-portal"))
    apps_client: str = field(default_factory=lambda: _env("MARSA_OIDC_APPS_CLIENT", "marsa-apps"))
    apps_client_secret: str = field(default_factory=lambda: _env("MARSA_OIDC_APPS_SECRET", ""))

    # Object storage (HD-11): fs (dev / tests) or s3 (OCI Object Storage S3 API, client's S3 service).
    storage: str = field(default_factory=lambda: _env("MARSA_STORAGE", "fs"))
    fs_root: str = field(default_factory=lambda: _env("MARSA_FS_ROOT", "/var/lib/marsa/objects"))
    s3_endpoint: str = field(default_factory=lambda: _env("MARSA_S3_ENDPOINT", ""))
    s3_region: str = field(default_factory=lambda: _env("MARSA_S3_REGION", "me-jeddah-1"))
    bucket_quarantine: str = field(default_factory=lambda: _env("MARSA_BUCKET_QUARANTINE", "marsa-quarantine"))
    bucket_published: str = field(default_factory=lambda: _env("MARSA_BUCKET_PUBLISHED", "marsa-published"))

    # Role names in Keycloak (mapped from directory groups there). Owner = any signed-in user
    # unless MARSA_PUBLISH_ROLE is set (flexibility over restriction).
    role_admin: str = field(default_factory=lambda: _env("MARSA_ROLE_ADMIN", "marsa-admin"))
    role_auditor: str = field(default_factory=lambda: _env("MARSA_ROLE_AUDITOR", "marsa-auditor"))
    role_data_owner: str = field(default_factory=lambda: _env("MARSA_ROLE_DATA_OWNER", "marsa-data-owner"))
    role_power_user: str = field(default_factory=lambda: _env("MARSA_ROLE_POWER_USER", "marsa-power-user"))
    publish_role: str = field(default_factory=lambda: _env("MARSA_PUBLISH_ROLE", ""))

    # How long an account's groups, as Keycloak holds them, are reused before they are read again (FR-12).
    access_recheck_s: int = field(default_factory=lambda: int(_env("MARSA_ACCESS_RECHECK_SECONDS", "120")))

    # Test hooks (never on in a real install).
    test_hooks: bool = field(default_factory=lambda: _env("MARSA_TEST_HOOKS", "0") == "1")

    @property
    def oidc_server_base(self) -> str:
        """Issuer URL as the containers reach it."""
        return self.oidc_internal or self.oidc_issuer

    @property
    def secure_cookies(self) -> bool:
        return self.apps_origin.startswith("https://")


DEV_SECRET = "dev-only-secret-change-me"
MIN_SECRET = 32


def secret_problem(cfg: Config) -> str | None:
    """Why this signing key must not be used, or None. Anyone who knows the key can forge access tickets and sessions."""
    if cfg.test_hooks:
        return None  # local development and tests only
    if not cfg.secret:
        return "MARSA_SECRET is empty"
    if cfg.secret == DEV_SECRET:
        return "MARSA_SECRET is the public development value"
    if any(ch.isspace() for ch in cfg.secret) or cfg.secret.startswith("#"):
        return "MARSA_SECRET holds spaces or a comment, not a key"
    if len(cfg.secret) < MIN_SECRET:
        return f"MARSA_SECRET is shorter than {MIN_SECRET} characters"
    return None


@lru_cache
def get_config() -> Config:
    return Config()

"""Admin settings (admin page), stored in the `settings` table with working defaults.

Every item marked TO SUPPLY in 02 / 03 is a setting with a default here, so the
build is never blocked waiting for a client figure (02 "Items to supply").
"""
from __future__ import annotations

import time
from typing import Any

from . import db

DEFAULTS: dict[str, Any] = {
    # FR-02: upload size limit (default 20 MB, decided 10 Dec 2026).
    "upload_limit_mb": 20,
    # FR-34 / HD-17: client-wide outside-host allowlist, written into each app's CSP.
    "allowlist": [],
    # S-2 / NFR-19: sliding access ticket. Working defaults until the client's cyber team sets them.
    "ticket_idle_minutes": 15,
    "ticket_max_hours": 10,
    # FR-27: storage quota per app and scope (browser-like 5 MB default).
    "store_quota_mb": 5,
    # FR-09 / FR-08: which scan categories send an upload to the data owner.
    # Default: personal data only; outside calls, unsafe code and storage are warnings to the owner
    # (flexibility over restriction; rule set to be agreed with the client's cyber team).
    "review_categories": ["personal_data"],
    # FR-37: privacy notice shown on first open of each app; bump the version to show it again.
    "notice_version": 1,
    "notice_en": "This app is hosted on the platform inside the Kingdom of Saudi Arabia. "
                 "Your access and use are logged. Do not copy personal data out of this app "
                 "unless your work needs it.",
    "notice_ar": "هذا التطبيق مستضاف على المنصة داخل المملكة العربية السعودية. "
                 "يتم تسجيل دخولك واستخدامك. لا تنسخ البيانات الشخصية خارج هذا التطبيق إلا إذا تطلب عملك ذلك.",
    # FR-21 / NFR-07: retention, default keep forever (0 = forever). PDPL specialist to confirm.
    "retention_audit_days": 0,
    "retention_versions_days": 0,
    "retention_backups_days": 0,
    # FR-36 classification choices (client's own scheme can replace these).
    "classifications": ["Public", "Internal", "Confidential", "Restricted"],
}

_cache: dict[str, Any] = {}
_cache_at = 0.0
_TTL = 5.0


def all_settings(fresh: bool = False) -> dict[str, Any]:
    global _cache, _cache_at
    if fresh or time.time() - _cache_at > _TTL:
        rows = db.all_rows("select key, value from settings")
        merged = dict(DEFAULTS)
        merged.update({r["key"]: r["value"] for r in rows if r["key"] in DEFAULTS})
        _cache, _cache_at = merged, time.time()
    return dict(_cache)


def get(key: str) -> Any:
    return all_settings()[key]


def update(changes: dict[str, Any], who: str) -> dict[str, Any]:
    bad = [k for k in changes if k not in DEFAULTS]
    if bad:
        raise KeyError(", ".join(bad))
    with db.conn() as c:
        for k, v in changes.items():
            c.execute(
                "insert into settings(key, value, changed_by) values (%s, %s, %s) "
                "on conflict (key) do update set value = excluded.value, changed_by = excluded.changed_by, changed_at = now()",
                (k, db.Jsonb(v), who),
            )
    return all_settings(fresh=True)

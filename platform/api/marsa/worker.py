"""Scan-and-publish worker (03 Components): python -m marsa.worker

Unpacks uploads, scans them, prepares the served copy (storage script in every
.html file) and writes it to the published bucket, then switches the app's
live pointer. Needs only PostgreSQL and object storage: no other network access.
"""
from __future__ import annotations

import logging
import signal
import time
import traceback
from urllib.parse import urlsplit

import psycopg

from . import audit, bundle, core, db, scan, settings
from .config import get_config
from .objects import PUBLISHED, QUARANTINE, store

log = logging.getLogger("marsa.worker")
_stop = False


def _platform_hosts() -> list[str]:
    cfg = get_config()
    return [urlsplit(cfg.apps_origin).hostname or "", urlsplit(cfg.portal_origin).hostname or ""]


def _load(version: dict) -> dict[str, bytes]:
    data = store().get(QUARANTINE, f"{version['app_id']}/{version['id']}/{version['filename']}")
    if data is None:
        raise RuntimeError("original upload missing from quarantine")
    return bundle.unpack(version["filename"], data)


def do_scan(version_id: str) -> None:
    v = db.one("select * from versions where id=%s", (version_id,))
    if not v or v["state"] != "scanning":
        return
    app = core.get_app(v["app_id"])
    try:
        files = _load(v)
    except bundle.InvalidUpload as e:
        findings = [{"category": "invalid", "rule": "file_type", "file": None, "line": None, "detail": r} for r in e.reasons]
        with db.conn() as c:
            c.execute("update versions set state='invalid', findings=%s, summary=%s where id=%s",
                      (db.Jsonb(findings), db.Jsonb({"invalid": True}), version_id))
            audit.record("system", "version.scan", app_id=v["app_id"], version_id=version_id, result="invalid",
                         detail={"reasons": e.reasons[:10]}, c=c)
            core.notify_owners(c, app, "scan_invalid", f"Version {v['number']} of '{app['title']}' was not accepted: {e.reasons[0]}")
        return
    s = settings.all_settings(fresh=True)
    findings = scan.scan(files, s["allowlist"], _platform_hosts())
    summary = scan.summarize(findings, app["personal_data"], s["review_categories"])
    summary["files"] = len(files)
    with db.conn() as c:
        state = "pending_review" if summary["needs_review"] else "approved"
        c.execute("update versions set state=%s, findings=%s, summary=%s, needs_review=%s where id=%s",
                  (state, db.Jsonb(findings), db.Jsonb(summary), summary["needs_review"], version_id))
        audit.record("system", "version.scan", app_id=v["app_id"], version_id=version_id,
                     result="flagged" if summary["needs_review"] else "clean",
                     detail={"counts": summary["counts"], "review_reasons": summary["review_reasons"]}, c=c)
        if summary["needs_review"]:
            core.notify(c, kind="review_needed", role=get_config().role_data_owner, app_id=v["app_id"],
                        message=f"'{app['title']}' version {v['number']} needs a data-owner review")
            core.notify_owners(c, app, "review_pending",
                               f"Version {v['number']} of '{app['title']}' is waiting for the data owner")
        else:
            core.enqueue(c, "publish", {"version_id": version_id})


def do_publish(version_id: str) -> None:
    v = db.one("select * from versions where id=%s", (version_id,))
    if not v or v["state"] != "approved":
        return
    files = bundle.served_copy(_load(v))
    prefix = f"{v['app_id']}/{v['id']}"
    for path, data in files.items():
        store().put(PUBLISHED, f"{prefix}/{path}", data)
    with db.conn() as c:
        app = c.execute("select * from apps where id=%s for update", (v["app_id"],)).fetchone()
        if not app or app["status"] == "deleted":
            return
        c.execute("update versions set state='published', published_at=now() where id=%s", (version_id,))
        # FR-16: the newest published version becomes live; an older one finishing late never replaces it.
        cur = c.execute("select number from versions where id=%s", (app["live_version"],)).fetchone() if app["live_version"] else None
        if not cur or cur["number"] < v["number"]:
            c.execute("update apps set live_version=%s, updated_at=now() where id=%s", (version_id, v["app_id"]))
        audit.record("system", "version.publish", app_id=v["app_id"], version_id=version_id, detail={"files": len(files)}, c=c)
        full = core.get_app(v["app_id"], c)
        core.notify_owners(c, full, "published", f"Version {v['number']} of '{app['title']}' is live")


def housekeeping() -> None:
    db.execute("delete from tab_data where expires_at < now()")


HANDLERS = {"scan": do_scan, "publish": do_publish}


def run_once() -> bool:
    """Claim and run one job. Returns True if a job ran."""
    with db.conn() as c:
        job = c.execute(
            "select * from jobs where state='queued' and run_after <= now() order by id for update skip locked limit 1"
        ).fetchone()
        if not job:
            return False
        c.execute("update jobs set state='running', attempts=attempts+1, updated_at=now() where id=%s", (job["id"],))
    try:
        HANDLERS[job["kind"]](**job["payload"])
        db.execute("update jobs set state='done', updated_at=now() where id=%s", (job["id"],))
    except Exception as e:  # retry with backoff, then fail
        log.error("job %s failed: %s", job["id"], traceback.format_exc())
        final = job["attempts"] + 1 >= 5
        db.execute("update jobs set state=%s, last_error=%s, run_after=now() + (%s || ' seconds')::interval, updated_at=now() where id=%s",
                   ("failed" if final else "queued", str(e)[:500], str(5 * (job["attempts"] + 1)), job["id"]))
    return True


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    db.migrate()

    def stop(*_):
        global _stop
        _stop = True
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    listener = psycopg.connect(get_config().database_url, autocommit=True)
    listener.execute("listen marsa_jobs")
    log.info("worker ready")
    last_house = 0.0
    while not _stop:
        while not _stop and run_once():
            pass
        if time.time() - last_house > 300:
            housekeeping()
            last_house = time.time()
        for _ in listener.notifies(timeout=2.0, stop_after=1):
            pass
    listener.close()
    db.close()


if __name__ == "__main__":
    main()

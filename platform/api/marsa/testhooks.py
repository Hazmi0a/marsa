"""Test hooks, only when MARSA_TEST_HOOKS=1 (never in a real install)."""
from __future__ import annotations

import time

from fastapi import APIRouter

from . import tickets

router = APIRouter(prefix="/api/_test")


@router.get("/expired-ticket")
def expired_ticket(app_id: str, user: str, tab: str = ""):
    """A genuine ticket whose idle time has run out (same tab id if given)."""
    return {"ticket": tickets.issue(app_id, user, True, [], 900, 36000, tab=tab or None, now=time.time() - 960)}

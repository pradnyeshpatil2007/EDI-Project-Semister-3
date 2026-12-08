"""
backend/app/api/routes_user.py

Manages learner profile storage under logs/user_profile.json.
Provides endpoints to fetch, save, update, and reset the learner's profile.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel

from app.schemas.course_schemas import UserProfile

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/user", tags=["user"])

PROFILE_PATH = Path("logs/user_profile.json")


def _get_stored_profile() -> Optional[UserProfile]:
    if not PROFILE_PATH.exists():
        return None
    try:
        data = json.loads(PROFILE_PATH.read_text(encoding="utf-8"))
        return UserProfile.model_validate(data)
    except Exception as e:
        logger.warning("Failed to load user profile from %s: %s", PROFILE_PATH, e)
        return None


def _save_stored_profile(profile: UserProfile) -> UserProfile:
    PROFILE_PATH.parent.mkdir(parents=True, exist_ok=True)
    PROFILE_PATH.write_text(profile.model_dump_json(indent=2), encoding="utf-8")
    return profile


@router.get("/profile", response_model=Optional[UserProfile])
async def get_profile() -> Optional[UserProfile]:
    """Retrieves the stored learner profile from logs/user_profile.json."""
    return _get_stored_profile()


@router.post("/profile", response_model=UserProfile)
async def update_profile(profile: UserProfile) -> UserProfile:
    """Creates or updates the learner profile in logs/user_profile.json."""
    return _save_stored_profile(profile)


@router.delete("/profile")
async def clear_profile() -> dict[str, str]:
    """Resets the learner profile."""
    if PROFILE_PATH.exists():
        PROFILE_PATH.unlink(missing_ok=True)
    return {"status": "cleared"}

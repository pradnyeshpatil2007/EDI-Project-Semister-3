"""
backend/app/main.py

FastAPI entry point. Registers CORS (frontend_origin from config), mounts both
routers, and does nothing else — all real logic lives in api/, agents/, core/, tools/.
"""

import sys
import asyncio

if sys.platform == "win32":
    try:
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    except Exception:
        pass

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.routes_course import router as course_router
from app.api.routes_quiz import router as quiz_router
from app.api.routes_user import router as user_router
from app.core.config import get_settings

settings = get_settings()

app = FastAPI(title="Autonomous Micro-Curriculum Architect")

app.add_middleware(
    CORSMiddleware,
    allow_origins=[settings.frontend_origin],
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(user_router)
app.include_router(course_router)
app.include_router(quiz_router)


@app.get("/health")
async def health_check() -> dict[str, str]:
    return {"status": "ok"}
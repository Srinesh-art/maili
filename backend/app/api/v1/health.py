from fastapi import APIRouter, Depends
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.db.session import get_db

router = APIRouter(prefix="/health", tags=["Health"])


@router.get("")
async def health_check(db: AsyncSession = Depends(get_db)):
    settings = get_settings()
    db_ok = False
    try:
        await db.execute(text("SELECT 1"))
        db_ok = True
    except Exception:
        db_ok = False

    return {
        "status": "ok" if db_ok else "degraded",
        "app": settings.app_name,
        "environment": settings.app_env,
        "database": "connected" if db_ok else "error",
        "integrations": {
            "gmail": {"mode": "live" if settings.is_google_configured else "not_configured", "configured": settings.is_google_configured},
            "google_calendar": {
                "mode": "live" if settings.is_google_configured else "not_configured",
                "configured": settings.is_google_configured,
            },
            "ai_provider": {
                "provider": settings.ai_provider,
                "model": settings.ai_model,
            },
        },
    }

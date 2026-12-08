from fastapi import APIRouter


from app.api.v1 import (
    auth,
    categories,
    commitments,
    dashboard,
    emails,
    health,
    integrations,
    meetings,
    replies,
    webhooks,
)

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(health.router)
api_router.include_router(auth.router)
api_router.include_router(integrations.router)
api_router.include_router(webhooks.router)
api_router.include_router(emails.router)
api_router.include_router(commitments.router)
api_router.include_router(categories.router)
api_router.include_router(meetings.router)
api_router.include_router(replies.router)
api_router.include_router(dashboard.router)


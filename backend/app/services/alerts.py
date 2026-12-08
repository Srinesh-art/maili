from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from app.db.session import AsyncSessionLocal
from app.models.workflow import NotificationRecord

async def deliver_alert_notification(notification_id: str, db_override: AsyncSession | None = None) -> str:
    if db_override is not None:
        return await _deliver(db_override, notification_id)
    async with AsyncSessionLocal() as db:
        return await _deliver(db, notification_id)

async def _deliver(db: AsyncSession, notification_id: str) -> str:
    notification = await db.scalar(select(NotificationRecord).where(NotificationRecord.id == notification_id))
    if not notification:
        return "not_found"
    if notification.delivery_status == "sent":
        return "already_sent"
    notification.delivery_status = "dashboard_only"
    await db.commit()
    return "dashboard_only"

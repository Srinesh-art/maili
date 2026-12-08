import asyncio
from celery import Celery
from celery.schedules import crontab

from app.core.config import get_settings

settings = get_settings()

celery_app = Celery(
    "aicraise_workers",
    broker=settings.celery_broker_url,
    backend=settings.celery_result_backend,
)

celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="UTC",
    enable_utc=True,
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    beat_schedule={
        "reconcile-gmail-every-5-minutes": {
            "task": "app.workers.celery_app.task_reconcile_mailbox",
            "schedule": crontab(minute="*/5"),
        },
        "renew-gmail-watches-daily": {
            "task": "app.workers.celery_app.task_renew_subscriptions",
            "schedule": crontab(hour=3, minute=15),
        },
    },
)


@celery_app.task(
    bind=True,
    autoretry_for=(Exception,),
    retry_backoff=60,
    retry_backoff_max=3600,
    max_retries=5,
)
def task_process_email(self, provider_message_id: str, job_id: str, connected_account_id: str | None = None):
    from app.services.pipeline import process_email_by_provider_id

    asyncio.run(
        process_email_by_provider_id(
            provider_message_id=provider_message_id,
            job_id=job_id,
            connected_account_id=connected_account_id,
        )
    )


@celery_app.task(
    bind=True,
    autoretry_for=(Exception,),
    retry_backoff=True,
    retry_backoff_max=300,
    max_retries=5,
)
def task_sync_gmail_history(self, connected_account_id: str, history_id: str | None = None):
    from app.services.reconciliation import sync_gmail_account_history

    return asyncio.run(
        sync_gmail_account_history(
            db=None,
            connected_account_id=connected_account_id,
            notification_history_id=history_id,
        )
    )


@celery_app.task
def task_reconcile_mailbox():
    from app.db.session import AsyncSessionLocal
    from app.services.reconciliation import reconcile_gmail_mailboxes

    async def _run():
        async with AsyncSessionLocal() as db:
            return await reconcile_gmail_mailboxes(db)

    return asyncio.run(_run())


@celery_app.task
def task_renew_subscriptions():
    from app.db.session import AsyncSessionLocal
    from app.services.reconciliation import renew_expiring_subscriptions

    async def _run():
        async with AsyncSessionLocal() as db:
            return await renew_expiring_subscriptions(db)

    return asyncio.run(_run())

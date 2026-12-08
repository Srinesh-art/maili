from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.logging import get_logger
from app.db.session import AsyncSessionLocal
from app.models.email import EmailMessage
from app.models.system import AuditLog, ProcessingJob, WebhookSubscription
from app.models.user import ConnectedAccount
from app.services.gmail.provider import GmailEmailProvider, GmailHistoryExpiredError
from app.services.gmail.token_manager import get_valid_gmail_token

logger = get_logger(__name__)


async def sync_gmail_account_history(
    db: Optional[AsyncSession],
    connected_account_id: str,
    notification_history_id: Optional[str] = None,
) -> dict:
    """
    Synchronizes a specific ConnectedAccount(provider='google_gmail'):
    1. Processes ALL history.list pages before updating delta_link.
    2. On HTTP 404 (expired historyId) or missing cursor, performs full inbox synchronization.
    3. Commits durable ProcessingJob rows (gmail:{account_id}:{msg_id}) + cursor transactionally.
    4. Dispatches committed jobs to Celery after commit.
    """
    if db is None:
        async with AsyncSessionLocal() as session:
            return await _sync_gmail_impl(session, connected_account_id, notification_history_id)
    return await _sync_gmail_impl(db, connected_account_id, notification_history_id)


async def _sync_gmail_impl(
    db: AsyncSession,
    connected_account_id: str,
    notification_history_id: Optional[str],
) -> dict:
    settings = get_settings()
    access_token, account = await get_valid_gmail_token(db, connected_account_id)
    gmail = GmailEmailProvider()

    full_sync_used = False
    if account.delta_link:
        try:
            added_ids, latest_history_id = await gmail.list_history_added_messages(
                access_token, account.delta_link
            )
        except GmailHistoryExpiredError:
            logger.warning("gmail_history_expired_full_sync", account_id=account.id)
            added_ids, latest_history_id = await gmail.list_all_inbox_message_ids(access_token)
            full_sync_used = True
    else:
        added_ids, latest_history_id = await gmail.list_all_inbox_message_ids(access_token)
        full_sync_used = True

    new_jobs: list[tuple[str, str]] = []
    for msg_id in added_ids:
        idempotency_key = f"gmail:{account.id}:{msg_id}"
        existing_job = await db.scalar(
            select(ProcessingJob).where(ProcessingJob.idempotency_key == idempotency_key)
        )
        if existing_job and existing_job.status in ("queued", "running", "completed"):
            continue
        job = existing_job or ProcessingJob(
            idempotency_key=idempotency_key,
            job_type="process_email",
            provider_message_id=msg_id,
            status="queued",
        )
        if not existing_job:
            db.add(job)
            await db.flush()
        new_jobs.append((msg_id, job.id))

    # Persist cursor transactionally ONLY after all pages & durable jobs are staged
    if latest_history_id:
        account.delta_link = latest_history_id
    elif notification_history_id and not account.delta_link:
        account.delta_link = notification_history_id
    account.last_synced_at = datetime.now(timezone.utc)

    db.add(
        AuditLog(
            actor_type="system",
            event_type="gmail_history_synced",
            entity_type="connected_account",
            entity_id=account.id,
            summary=(
                f"Gmail {'full' if full_sync_used else 'incremental'} sync discovered "
                f"{len(added_ids)} message(s), queued {len(new_jobs)} new job(s)"
            ),
            metadata_json={"full_sync": full_sync_used, "history_id": account.delta_link},
        )
    )
    await db.commit()

    # Dispatch committed jobs to Celery after DB commit
    if settings.celery_enabled:
        from app.workers.celery_app import task_process_email

        for msg_id, job_id in new_jobs:
            try:
                task_process_email.delay(msg_id, job_id, account.id)
            except Exception as exc:
                logger.warning("gmail_job_dispatch_deferred_to_reconcile", job_id=job_id, error=str(exc))
    else:
        from app.services.pipeline import process_email_by_provider_id

        for msg_id, job_id in new_jobs:
            await process_email_by_provider_id(
                provider_message_id=msg_id,
                job_id=job_id,
                db_override=db,
                connected_account_id=account.id,
            )

    return {
        "account_id": account.id,
        "full_sync": full_sync_used,
        "discovered": len(added_ids),
        "queued": len(new_jobs),
        "history_id": account.delta_link,
    }


async def _recover_undispatched_queued_jobs(db: AsyncSession) -> int:
    """
    Finds committed ProcessingJob rows still in 'queued' state (e.g., crash between
    DB commit and Celery dispatch) and dispatches/processes them safely.
    """
    settings = get_settings()
    stale_cutoff = datetime.now(timezone.utc) - timedelta(seconds=30)
    queued_jobs = (
        await db.scalars(
            select(ProcessingJob).where(
                ProcessingJob.status == "queued",
                ProcessingJob.job_type == "process_email",
                ProcessingJob.created_at <= stale_cutoff,
            )
        )
    ).all()

    recovered = 0
    for job in queued_jobs:
        if not job.provider_message_id:
            continue
        # This deployment processes Gmail jobs only; legacy provider jobs stay untouched.
        if not job.idempotency_key.startswith("gmail:"):
            continue
        parts = job.idempotency_key.split(":", 2)
        account_id = parts[1] if len(parts) == 3 else None

        if settings.celery_enabled:
            from app.workers.celery_app import task_process_email

            try:
                task_process_email.delay(job.provider_message_id, job.id, account_id)
                recovered += 1
            except Exception:
                pass
        else:
            from app.services.pipeline import process_email_by_provider_id

            await process_email_by_provider_id(
                provider_message_id=job.provider_message_id,
                job_id=job.id,
                db_override=db,
                connected_account_id=account_id,
            )
            recovered += 1
    return recovered


async def reconcile_gmail_mailboxes(db: AsyncSession) -> dict:
    """Recover queued Gmail jobs and incrementally sync every active Gmail account."""
    recovered_jobs = await _recover_undispatched_queued_jobs(db)
    accounts = (await db.scalars(select(ConnectedAccount).where(ConnectedAccount.provider == "google_gmail", ConnectedAccount.status == "active"))).all()
    results = []
    for account in accounts:
        try:
            results.append(await sync_gmail_account_history(db, account.id))
        except Exception as exc:
            logger.error("gmail_reconcile_failed", account_id=account.id, error=str(exc))
    return {"recovered_jobs": recovered_jobs, "gmail_accounts": len(results), "gmail_results": results}


async def renew_expiring_subscriptions(db: AsyncSession) -> dict:
    """Renew Gmail Pub/Sub watches only; no legacy provider subscriptions are used."""
    threshold = datetime.now(timezone.utc) + timedelta(days=6)
    subs = (await db.scalars(select(WebhookSubscription).where(WebhookSubscription.status == "active", WebhookSubscription.provider_watch_id.like("gmail-watch:%")))).all()
    renewed = 0
    settings = get_settings()
    for sub in subs:
        exp = sub.expires_at.replace(tzinfo=timezone.utc) if sub.expires_at.tzinfo is None else sub.expires_at
        if exp > threshold or not sub.connected_account_id:
            continue
        try:
            token, account = await get_valid_gmail_token(db, sub.connected_account_id)
            history_id, new_exp = await GmailEmailProvider().watch_mailbox(token, settings.gmail_pubsub_topic)
            sub.expires_at = new_exp
            if history_id and not account.delta_link:
                account.delta_link = history_id
            renewed += 1
        except Exception as exc:
            sub.status = "failed"
            logger.error("gmail_watch_renewal_failed", sub_id=sub.id, error=str(exc))
    await db.commit()
    return {"renewed": renewed}

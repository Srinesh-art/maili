from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, require_roles
from app.db.session import get_db
from app.models.system import AuditLog
from app.models.user import User
from app.models.work import Commitment, Task
from app.services.event_bus import event_bus

router = APIRouter(prefix="/commitments", tags=["Commitments & Tasks"])

VALID_STATUSES = {
    "Pending",
    "In Progress",
    "Awaiting External Response",
    "Completed",
    "Overdue",
    "Cancelled",
}


class CommitmentStatusUpdate(BaseModel):
    status: str = Field(...)
    responsible_person: Optional[str] = None


class CommitmentCreate(BaseModel):
    title: str = Field(min_length=3, max_length=300)
    description: str = ""
    responsible_person: Optional[str] = None
    related_organization: Optional[str] = None
    deadline: Optional[datetime] = None
    priority: str = Field(default="medium", pattern="^(low|medium|high|critical)$")


@router.get("")
async def list_commitments(
    status: Optional[str] = Query(default=None),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    stmt = select(Commitment).where(Commitment.owner_user_id == current_user.id).order_by(desc(Commitment.created_at))
    if status:
        stmt = stmt.where(Commitment.status == status)
    items = (await db.scalars(stmt)).all()
    now = datetime.now(timezone.utc)
    result = []
    for c in items:
        computed_status = c.status
        if (
            c.deadline
            and c.status not in ("Completed", "Cancelled")
            and (c.deadline.replace(tzinfo=timezone.utc) if c.deadline.tzinfo is None else c.deadline) < now
        ):
            computed_status = "Overdue"
        result.append(
            {
                "id": c.id,
                "source_email_id": c.source_email_id,
                "title": c.title,
                "description": c.description,
                "responsible_person": c.responsible_person,
                "related_organization": c.related_organization,
                "deadline": c.deadline,
                "priority": c.priority,
                "status": computed_status,
                "updated_at": c.updated_at,
            }
        )
    return result


@router.post("", status_code=201)
async def create_commitment(
    payload: CommitmentCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("ceo", "executive_assistant", "admin")),
):
    c = Commitment(
        owner_user_id=current_user.id,
        title=payload.title,
        description=payload.description,
        responsible_person=payload.responsible_person,
        related_organization=payload.related_organization,
        deadline=payload.deadline,
        priority=payload.priority,
        status="Pending",
    )
    db.add(c)
    db.add(
        AuditLog(
            actor_user_id=current_user.id,
            actor_type="user",
            event_type="commitment_created",
            entity_type="commitment",
            entity_id=c.id,
            summary=f"Created commitment: {c.title}",
        )
    )
    await db.commit()
    await db.refresh(c)
    await event_bus.publish("commitment_updated", {"owner_user_id": current_user.id, "commitment_id": c.id, "status": c.status})
    return c


@router.patch("/{commitment_id}")
async def update_commitment_status(
    commitment_id: str,
    payload: CommitmentStatusUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("ceo", "executive_assistant", "admin")),
):
    if payload.status not in VALID_STATUSES:
        raise HTTPException(status_code=400, detail=f"Invalid status. Must be one of {sorted(VALID_STATUSES)}")
    c = await db.scalar(select(Commitment).where(Commitment.id == commitment_id, Commitment.owner_user_id == current_user.id))
    if not c:
        raise HTTPException(status_code=404, detail="Commitment not found")

    old_status = c.status
    c.status = payload.status
    if payload.responsible_person is not None:
        c.responsible_person = payload.responsible_person

    # Sync linked tasks
    tasks = (await db.scalars(select(Task).where(Task.commitment_id == c.id, Task.owner_user_id == current_user.id))).all()
    for t in tasks:
        if payload.status == "Completed":
            t.status = "done"
        elif payload.status == "Cancelled":
            t.status = "cancelled"
        elif payload.status == "In Progress":
            t.status = "in_progress"

    db.add(
        AuditLog(
            actor_user_id=current_user.id,
            actor_type="user",
            event_type="commitment_status_updated",
            entity_type="commitment",
            entity_id=c.id,
            summary=f"Commitment '{c.title[:60]}' status changed: {old_status} -> {payload.status}",
        )
    )
    await db.commit()
    await db.refresh(c)
    await event_bus.publish("commitment_updated", {"owner_user_id": current_user.id, "commitment_id": c.id, "status": c.status})
    return {
        "id": c.id,
        "title": c.title,
        "status": c.status,
        "responsible_person": c.responsible_person,
        "updated_at": c.updated_at,
    }

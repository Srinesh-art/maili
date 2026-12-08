import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import JSON, DateTime, ForeignKey, Index, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin


class SuggestedReply(Base, TimestampMixin):
    __tablename__ = "suggested_replies"
    __table_args__ = (
        Index("ix_suggested_replies_status", "status"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    email_id: Mapped[str] = mapped_column(ForeignKey("email_messages.id", ondelete="CASCADE"), nullable=False)
    recipients_json: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    cc_json: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    subject: Mapped[str] = mapped_column(String(500), nullable=False)
    body_text: Mapped[str] = mapped_column(Text, nullable=False)
    edited_body_text: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    provider_draft_id: Mapped[Optional[str]] = mapped_column("graph_draft_id", String(255), nullable=True)
    status: Mapped[str] = mapped_column(
        String(40), default="pending_approval", nullable=False
    )  # pending_approval | approved_sent | rejected | superseded
    sent_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


class ApprovalRecord(Base, TimestampMixin):
    __tablename__ = "approval_records"
    __table_args__ = (
        Index("ix_approval_records_action_type", "action_type"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    approved_by_user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    action_type: Mapped[str] = mapped_column(
        String(60), nullable=False
    )  # send_reply | reject_reply | create_calendar_event | update_calendar_event
    target_id: Mapped[str] = mapped_column(String(36), nullable=False)
    decision: Mapped[str] = mapped_column(String(30), nullable=False)  # approved | rejected
    comment: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    payload_snapshot_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)


class NotificationRecord(Base, TimestampMixin):
    __tablename__ = "notification_records"
    __table_args__ = (
        Index("ix_notification_records_email_id", "email_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    email_id: Mapped[str] = mapped_column(ForeignKey("email_messages.id", ondelete="CASCADE"), nullable=False)
    dedup_key: Mapped[str] = mapped_column(String(255), unique=True, index=True, nullable=False)
    channel: Mapped[str] = mapped_column(String(40), default="dashboard_and_email", nullable=False)
    priority: Mapped[str] = mapped_column(String(20), nullable=False)
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    delivery_status: Mapped[str] = mapped_column(String(40), default="sent", nullable=False)
    sent_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

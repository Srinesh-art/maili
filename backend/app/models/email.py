import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin


class EmailThread(Base, TimestampMixin):
    __tablename__ = "email_threads"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    conversation_id: Mapped[str] = mapped_column(String(255), unique=True, index=True, nullable=False)
    subject: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    participants_json: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    last_message_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), index=True, nullable=True)
    message_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    messages: Mapped[list["EmailMessage"]] = relationship(back_populates="thread", cascade="all, delete-orphan")


class EmailMessage(Base, TimestampMixin):
    __tablename__ = "email_messages"
    __table_args__ = (
        Index("ix_email_messages_received_at", "received_at"),
        Index("ix_email_messages_sender_email", "sender_email"),
        Index("ix_email_messages_processing_status", "processing_status"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    provider_message_id: Mapped[str] = mapped_column("graph_message_id", String(255), unique=True, index=True, nullable=False)
    internet_message_id: Mapped[Optional[str]] = mapped_column(String(255), index=True, nullable=True)
    thread_id: Mapped[Optional[str]] = mapped_column(ForeignKey("email_threads.id", ondelete="SET NULL"), nullable=True)
    connected_account_id: Mapped[Optional[str]] = mapped_column(
        ForeignKey("connected_accounts.id", ondelete="SET NULL"), nullable=True
    )

    sender_name: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    sender_email: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    to_recipients_json: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    cc_recipients_json: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    subject: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    body_preview: Mapped[str] = mapped_column(Text, default="", nullable=False)
    body_text: Mapped[str] = mapped_column(Text, default="", nullable=False)
    body_hash: Mapped[str] = mapped_column(String(64), default="", index=True, nullable=False)

    has_attachments: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    attachments_metadata_json: Mapped[list] = mapped_column(JSON, default=list, nullable=False)

    direction: Mapped[str] = mapped_column(String(20), default="incoming", nullable=False)  # incoming | outgoing
    is_read: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    mailbox_folder: Mapped[str] = mapped_column("outlook_folder", String(120), default="Inbox", nullable=False)
    categories_json: Mapped[list] = mapped_column("outlook_categories_json", JSON, default=list, nullable=False)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    processing_status: Mapped[str] = mapped_column(
        String(40), default="pending", nullable=False
    )  # pending | processing | completed | failed | skipped_spam

    thread: Mapped[Optional["EmailThread"]] = relationship(back_populates="messages")
    analysis: Mapped[Optional["EmailAnalysis"]] = relationship(
        back_populates="email", uselist=False, cascade="all, delete-orphan"
    )


class EmailCategory(Base, TimestampMixin):
    __tablename__ = "email_categories"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    name: Mapped[str] = mapped_column(String(120), unique=True, nullable=False)
    category_label: Mapped[str] = mapped_column("outlook_category_name", String(120), nullable=False)
    category_color: Mapped[str] = mapped_column("outlook_color", String(40), default="preset0", nullable=False)
    target_folder: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    auto_move_enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    description: Mapped[str] = mapped_column(String(500), default="", nullable=False)


class EmailAnalysis(Base, TimestampMixin):
    __tablename__ = "email_analysis"
    __table_args__ = (
        UniqueConstraint("email_id", name="uq_email_analysis_email_id"),
        Index("ix_email_analysis_priority", "priority"),
        Index("ix_email_analysis_primary_category", "primary_category"),
        Index("ix_email_analysis_security_status", "security_status"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    email_id: Mapped[str] = mapped_column(ForeignKey("email_messages.id", ondelete="CASCADE"), nullable=False)
    category_id: Mapped[Optional[str]] = mapped_column(ForeignKey("email_categories.id", ondelete="SET NULL"), nullable=True)

    primary_category: Mapped[str] = mapped_column(String(120), nullable=False)
    secondary_tags_json: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    organization: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    main_purpose: Mapped[str] = mapped_column(Text, default="", nullable=False)
    important_information_json: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    required_action: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    responsible_person: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    deadline: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    priority: Mapped[str] = mapped_column(String(20), default="medium", nullable=False)  # critical | high | medium | low
    priority_reasons_json: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    reply_required: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    ceo_decision_required: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    escalation_required: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    suggested_action: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    confidence: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)

    # Separate security classification
    security_status: Mapped[str] = mapped_column(
        String(40), default="clean", nullable=False
    )  # clean | spam | phishing | suspicious
    security_reasons_json: Mapped[list] = mapped_column(JSON, default=list, nullable=False)

    # Epistemic separation: Confirmed facts vs Inferred vs AI Recommendations
    confirmed_facts_json: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    inferred_info_json: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    ai_recommendations_json: Mapped[list] = mapped_column(JSON, default=list, nullable=False)

    raw_structured_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    model_provider: Mapped[str] = mapped_column(String(50), default="mock", nullable=False)
    model_name: Mapped[str] = mapped_column(String(100), default="mock-v1", nullable=False)

    email: Mapped["EmailMessage"] = relationship(back_populates="analysis")

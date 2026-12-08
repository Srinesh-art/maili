from typing import Literal, Optional
from pydantic import BaseModel, Field

ALLOWED_CATEGORIES = [
    "Startup Applications",
    "Startup Progress and Incubation",
    "Investment and Funding",
    "Government and Institutional Partnerships",
    "Corporate Partnerships and CSR",
    "Internal Management",
    "Finance and Accounts",
    "Events and Programs",
    "Meetings and Appointments",
    "General Communication",
    "Urgent / Action Required",
]

CategoryLiteral = Literal[
    "Startup Applications",
    "Startup Progress and Incubation",
    "Investment and Funding",
    "Government and Institutional Partnerships",
    "Corporate Partnerships and CSR",
    "Internal Management",
    "Finance and Accounts",
    "Events and Programs",
    "Meetings and Appointments",
    "General Communication",
    "Urgent / Action Required",
]

PriorityLiteral = Literal["low", "medium", "high", "critical"]
SecurityLiteral = Literal["clean", "spam", "phishing", "suspicious"]


class ExtractedCommitmentSchema(BaseModel):
    title: str
    description: str = ""
    responsible_person: Optional[str] = None
    related_organization: Optional[str] = None
    deadline: Optional[str] = None
    priority: PriorityLiteral = "medium"


class MeetingRequestSchema(BaseModel):
    is_meeting_request: bool = False
    title: Optional[str] = None
    proposed_start_iso: Optional[str] = None
    duration_minutes: int = 30
    timezone: str = "Asia/Kolkata"
    attendees: list[str] = Field(default_factory=list)


class DraftReplySchema(BaseModel):
    subject: str
    body_text: str
    to_recipients: list[str] = Field(default_factory=list)
    cc_recipients: list[str] = Field(default_factory=list)


class StructuredEmailAnalysis(BaseModel):
    sender: str
    organization: Optional[str] = None
    subject: str
    received_date: str
    category: CategoryLiteral
    secondary_tags: list[str] = Field(default_factory=list)
    main_purpose: str
    important_information: list[str] = Field(default_factory=list)
    required_action: Optional[str] = None
    responsible_person: Optional[str] = None
    deadline: Optional[str] = None
    priority: PriorityLiteral
    priority_reasons: list[str] = Field(default_factory=list)
    reply_required: bool = False
    ceo_decision_required: bool = False
    escalation_required: bool = False
    suggested_action: Optional[str] = None
    confidence: float = Field(ge=0.0, le=1.0)

    security_status: SecurityLiteral = "clean"
    security_reasons: list[str] = Field(default_factory=list)

    confirmed_facts: list[str] = Field(default_factory=list)
    inferred_info: list[str] = Field(default_factory=list)
    ai_recommendations: list[str] = Field(default_factory=list)

    extracted_commitments: list[ExtractedCommitmentSchema] = Field(default_factory=list)
    meeting_request: MeetingRequestSchema = Field(default_factory=MeetingRequestSchema)
    suggested_reply: Optional[DraftReplySchema] = None

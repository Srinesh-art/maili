from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Optional, Protocol


@dataclass
class EmailAttachment:
    attachment_id: str
    name: str
    content_type: str
    size: int
    is_inline: bool = False


@dataclass
class EmailMessageData:
    provider_message_id: str
    conversation_id: str
    internet_message_id: Optional[str]
    sender_name: str
    sender_email: str
    to_recipients: list[str]
    cc_recipients: list[str]
    subject: str
    body_preview: str
    body_text: str
    received_at: datetime
    is_read: bool = False
    direction: str = "incoming"
    mailbox_folder: str = "Inbox"
    categories: list[str] = field(default_factory=list)
    attachments: list[EmailAttachment] = field(default_factory=list)


@dataclass
class GmailWatchSubscription:
    subscription_id: str
    resource: str
    change_type: str
    expiration_datetime: datetime
    notification_url: str


class EmailProvider(Protocol):
    provider_name: str

    async def connect(self, access_token: str = "") -> dict[str, Any]: ...
    async def disconnect(self) -> dict[str, Any]: ...
    async def get_profile(self, access_token: str = "") -> dict[str, Any]: ...
    async def list_messages(
        self,
        access_token: str = "",
        folder: Optional[str] = None,
        is_read: Optional[bool] = None,
        category: Optional[str] = None,
        search: Optional[str] = None,
        page: int = 1,
        page_size: int = 20,
        db: Any = None,
    ) -> tuple[list[EmailMessageData], int]: ...
    async def get_message(
        self, access_token: str, message_id: str, db: Any = None
    ) -> EmailMessageData: ...
    async def get_thread(
        self, access_token: str, conversation_id: str, db: Any = None
    ) -> list[EmailMessageData]: ...
    async def get_conversation_messages(
        self, access_token: str, conversation_id: str, db: Any = None
    ) -> list[EmailMessageData]: ...
    async def mark_as_read(
        self, access_token: str, message_id: str, is_read: bool = True, db: Any = None
    ) -> bool: ...
    async def apply_category(
        self, access_token: str, message_id: str, category: str, db: Any = None
    ) -> list[str]: ...
    async def apply_categories(
        self, access_token: str, message_id: str, categories: list[str], db: Any = None
    ) -> list[str]: ...
    async def move_message(
        self, access_token: str, message_id: str, destination_folder: str, db: Any = None
    ) -> str: ...
    async def get_attachments_metadata(
        self, access_token: str, message_id: str, db: Any = None
    ) -> list[EmailAttachment]: ...
    async def list_recent_or_delta(
        self, access_token: str, delta_link: Optional[str] = None, db: Any = None
    ) -> tuple[list[EmailMessageData], Optional[str]]: ...
    async def create_subscription(
        self, access_token: str, notification_url: str, client_state: str
    ) -> GmailWatchSubscription: ...
    async def renew_subscription(
        self, access_token: str, subscription_id: str
    ) -> GmailWatchSubscription: ...
    async def create_draft_reply(
        self,
        access_token: str,
        in_reply_to_message_id: str,
        to_recipients: list[str],
        cc_recipients: list[str],
        subject: str,
        body_text: str,
    ) -> str: ...
    async def send_mail(
        self,
        access_token: str,
        to_recipients: list[str],
        cc_recipients: list[str],
        subject: str,
        body_text: str,
        draft_id: Optional[str] = None,
    ) -> bool: ...


# Preserve backward-compatible alias
GraphProvider = EmailProvider

import asyncio
import base64
from datetime import datetime, timezone
from email.message import EmailMessage as MimeEmailMessage
from email.utils import getaddresses, parseaddr, parsedate_to_datetime
from typing import Any, Optional
from urllib.parse import urlencode

import httpx
from bs4 import BeautifulSoup

from app.core.config import get_settings
from app.core.logging import get_logger
from app.services.email.base import EmailAttachment, EmailMessageData, GmailWatchSubscription

logger = get_logger(__name__)
GMAIL_BASE = "https://gmail.googleapis.com/gmail/v1/users/me"


class GmailHistoryExpiredError(Exception):
    """Raised when Gmail history.list returns HTTP 404 (historyId too old)."""


def _decode_b64url(data: str) -> str:
    if not data:
        return ""
    padded = data + "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8", errors="replace")


def _strip_html(html: str) -> str:
    if not html:
        return ""
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style"]):
        tag.decompose()
    return soup.get_text(separator="\n", strip=True)


def _extract_body_and_attachments(
    payload: dict[str, Any],
) -> tuple[str, list[EmailAttachment]]:
    plain_parts: list[str] = []
    html_parts: list[str] = []
    attachments: list[EmailAttachment] = []

    def _walk(part: dict[str, Any]) -> None:
        mime = (part.get("mimeType") or "").lower()
        filename = part.get("filename") or ""
        body = part.get("body") or {}

        if filename and body.get("attachmentId"):
            attachments.append(
                EmailAttachment(
                    attachment_id=body["attachmentId"],
                    name=filename,
                    content_type=mime or "application/octet-stream",
                    size=int(body.get("size", 0)),
                    is_inline=False,
                )
            )
        elif mime == "text/plain" and body.get("data"):
            plain_parts.append(_decode_b64url(body["data"]))
        elif mime == "text/html" and body.get("data"):
            html_parts.append(_decode_b64url(body["data"]))

        for child in part.get("parts", []) or []:
            _walk(child)

    _walk(payload)
    if plain_parts:
        text = "\n".join(plain_parts).strip()
    elif html_parts:
        text = _strip_html("\n".join(html_parts))
    else:
        text = ""
    return text, attachments


def _build_mime_raw(
    to_recipients: list[str],
    cc_recipients: list[str],
    subject: str,
    body_text: str,
    in_reply_to: Optional[str] = None,
    references: Optional[str] = None,
) -> str:
    msg = MimeEmailMessage()
    msg["To"] = ", ".join(to_recipients)
    if cc_recipients:
        msg["Cc"] = ", ".join(cc_recipients)
    msg["Subject"] = subject
    if in_reply_to:
        msg["In-Reply-To"] = in_reply_to
        msg["References"] = references or in_reply_to
    msg.set_content(body_text)
    return base64.urlsafe_b64encode(msg.as_bytes()).decode("ascii")


class GmailEmailProvider:
    """
    Gmail API v1 provider supporting OAuth 2.0 (gmail.readonly + gmail.compose),
    incremental history sync, Pub/Sub watch, thread retrieval, drafts, and
    explicitly approved reply sending.
    """

    provider_name = "google_gmail"

    @staticmethod
    def build_authorize_url(state: str) -> str:
        settings = get_settings()
        params = urlencode(
            {
                "client_id": settings.google_client_id,
                "redirect_uri": settings.gmail_redirect_uri,
                "response_type": "code",
                "scope": settings.gmail_scopes,
                "access_type": "offline",
                "include_granted_scopes": "true",
                "prompt": "consent",
                "state": state,
            }
        )
        return f"https://accounts.google.com/o/oauth2/v2/auth?{params}"

    @staticmethod
    async def exchange_code_for_tokens(code: str) -> dict[str, Any]:
        settings = get_settings()
        async with httpx.AsyncClient(timeout=20.0) as client:
            resp = await client.post(
                "https://oauth2.googleapis.com/token",
                data={
                    "client_id": settings.google_client_id,
                    "client_secret": settings.google_client_secret,
                    "code": code,
                    "redirect_uri": settings.gmail_redirect_uri,
                    "grant_type": "authorization_code",
                },
            )
            resp.raise_for_status()
            return resp.json()

    async def _request(
        self,
        method: str,
        url: str,
        access_token: str,
        params: Optional[dict[str, Any]] = None,
        json_body: Optional[dict[str, Any]] = None,
        max_retries: int = 3,
    ) -> dict[str, Any]:
        headers = {"Authorization": f"Bearer {access_token}"}
        async with httpx.AsyncClient(timeout=30.0) as client:
            for attempt in range(max_retries):
                resp = await client.request(
                    method, url, headers=headers, params=params, json=json_body
                )
                if resp.status_code == 429 or resp.status_code >= 500:
                    retry_after = int(resp.headers.get("Retry-After", 2 ** (attempt + 1)))
                    logger.warning(
                        "gmail_api_retry",
                        status=resp.status_code,
                        retry_after=retry_after,
                        attempt=attempt + 1,
                    )
                    await asyncio.sleep(min(retry_after, 30))
                    continue
                if resp.status_code == 404 and "/history" in url:
                    raise GmailHistoryExpiredError("Gmail historyId expired (404)")
                resp.raise_for_status()
                return resp.json() if resp.content else {}
        raise RuntimeError(f"Gmail API request failed after {max_retries} attempts")

    def _parse_message(self, raw: dict[str, Any]) -> EmailMessageData:
        payload = raw.get("payload", {})
        headers_list = payload.get("headers", [])
        headers = {h["name"].lower(): h["value"] for h in headers_list if "name" in h and "value" in h}

        sender_name, sender_email = parseaddr(headers.get("from", ""))
        to_addrs = [addr for _, addr in getaddresses([headers.get("to", "")]) if addr]
        cc_addrs = [addr for _, addr in getaddresses([headers.get("cc", "")]) if addr]

        received_dt = datetime.now(timezone.utc)
        if headers.get("date"):
            try:
                dt = parsedate_to_datetime(headers["date"])
                received_dt = dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt
            except Exception:
                pass
        elif raw.get("internalDate"):
            received_dt = datetime.fromtimestamp(int(raw["internalDate"]) / 1000.0, tz=timezone.utc)

        body_text, attachments = _extract_body_and_attachments(payload)
        label_ids = raw.get("labelIds", []) or []
        is_outbound = "SENT" in label_ids or "DRAFT" in label_ids
        is_read = "UNREAD" not in label_ids
        folder = "Sent" if "SENT" in label_ids else ("Inbox" if "INBOX" in label_ids else "Archived")

        return EmailMessageData(
            provider_message_id=raw["id"],
            conversation_id=raw.get("threadId", raw["id"]),
            internet_message_id=headers.get("message-id"),
            sender_name=sender_name,
            sender_email=sender_email,
            to_recipients=to_addrs,
            cc_recipients=cc_addrs,
            subject=headers.get("subject", "(No Subject)"),
            body_preview=raw.get("snippet", "")[:240],
            body_text=body_text or raw.get("snippet", ""),
            received_at=received_dt,
            is_read=is_read,
            direction="outgoing" if is_outbound else "incoming",
            mailbox_folder=folder,
            categories=list(label_ids),
            attachments=attachments,
        )

    async def connect(self, access_token: str = "") -> dict[str, Any]:
        profile = await self.get_profile(access_token)
        return {"status": "connected", "provider": self.provider_name, "profile": profile}

    async def disconnect(self) -> dict[str, Any]:
        return {"status": "disconnected", "provider": self.provider_name}

    async def get_profile(self, access_token: str = "") -> dict[str, Any]:
        data = await self._request("GET", f"{GMAIL_BASE}/profile", access_token)
        return {
            "email": data.get("emailAddress"),
            "history_id": str(data.get("historyId", "")),
            "messages_total": data.get("messagesTotal", 0),
        }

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
    ) -> tuple[list[EmailMessageData], int]:
        params: dict[str, Any] = {"maxResults": page_size}
        q_parts: list[str] = []
        if folder and folder.lower() == "inbox":
            q_parts.append("in:inbox")
        elif folder and folder.lower() == "sent":
            q_parts.append("in:sent")
        if is_read is False:
            q_parts.append("is:unread")
        elif is_read is True:
            q_parts.append("is:read")
        if search:
            q_parts.append(search)
        if q_parts:
            params["q"] = " ".join(q_parts)

        data = await self._request("GET", f"{GMAIL_BASE}/messages", access_token, params=params)
        refs = data.get("messages", []) or []
        msgs: list[EmailMessageData] = []
        for ref in refs:
            msgs.append(await self.get_message(access_token, ref["id"]))
        return msgs, int(data.get("resultSizeEstimate", len(msgs)))

    async def get_message(self, access_token: str, message_id: str, db: Any = None) -> EmailMessageData:
        data = await self._request(
            "GET",
            f"{GMAIL_BASE}/messages/{message_id}",
            access_token,
            params={"format": "full"},
        )
        return self._parse_message(data)

    async def get_thread(
        self, access_token: str, conversation_id: str, db: Any = None
    ) -> list[EmailMessageData]:
        return await self.get_conversation_messages(access_token, conversation_id, db=db)

    async def get_conversation_messages(
        self, access_token: str, conversation_id: str, db: Any = None
    ) -> list[EmailMessageData]:
        data = await self._request(
            "GET",
            f"{GMAIL_BASE}/threads/{conversation_id}",
            access_token,
            params={"format": "full"},
        )
        raw_msgs = data.get("messages", []) or []
        return sorted([self._parse_message(m) for m in raw_msgs], key=lambda x: x.received_at)

    async def list_history_added_messages(
        self, access_token: str, start_history_id: str
    ) -> tuple[list[str], str]:
        """
        Paginates through ALL pages of users.history.list starting at start_history_id.
        Returns (unique_added_message_ids, latest_history_id).
        """
        page_token: Optional[str] = None
        added_ids: list[str] = []
        seen: set[str] = set()
        latest_history_id = start_history_id

        while True:
            params: dict[str, Any] = {
                "startHistoryId": start_history_id,
                "historyTypes": "messageAdded",
                "maxResults": 500,
            }
            if page_token:
                params["pageToken"] = page_token

            data = await self._request("GET", f"{GMAIL_BASE}/history", access_token, params=params)
            if data.get("historyId"):
                latest_history_id = str(data["historyId"])

            for record in data.get("history", []) or []:
                for item in record.get("messagesAdded", []) or []:
                    msg = item.get("message") or {}
                    msg_id = msg.get("id")
                    labels = msg.get("labelIds") or []
                    if not msg_id or msg_id in seen:
                        continue
                    # Ignore SENT / DRAFT additions to prevent outbound loops
                    if "SENT" in labels or "DRAFT" in labels:
                        continue
                    seen.add(msg_id)
                    added_ids.append(msg_id)

            page_token = data.get("nextPageToken")
            if not page_token:
                break

        return added_ids, latest_history_id

    async def list_all_inbox_message_ids(self, access_token: str) -> tuple[list[str], str]:
        """
        Full synchronization fallback (used on initial sync or HTTP 404 expired historyId):
        paginates through ALL pages of users.messages.list in Inbox and fetches current historyId.
        """
        profile = await self.get_profile(access_token)
        latest_history_id = profile.get("history_id", "")

        page_token: Optional[str] = None
        all_ids: list[str] = []
        seen: set[str] = set()

        while True:
            params: dict[str, Any] = {"q": "in:inbox", "maxResults": 500}
            if page_token:
                params["pageToken"] = page_token
            data = await self._request("GET", f"{GMAIL_BASE}/messages", access_token, params=params)
            for m in data.get("messages", []) or []:
                mid = m.get("id")
                if mid and mid not in seen:
                    seen.add(mid)
                    all_ids.append(mid)
            page_token = data.get("nextPageToken")
            if not page_token:
                break

        return all_ids, latest_history_id

    async def watch_mailbox(self, access_token: str, topic_name: str) -> tuple[str, datetime]:
        data = await self._request(
            "POST",
            f"{GMAIL_BASE}/watch",
            access_token,
            json_body={
                "topicName": topic_name,
                "labelIds": ["INBOX"],
                "labelFilterBehavior": "INCLUDE",
            },
        )
        history_id = str(data.get("historyId", ""))
        exp_ms = int(data.get("expiration", 0))
        expires_at = datetime.fromtimestamp(exp_ms / 1000.0, tz=timezone.utc)
        return history_id, expires_at

    # Under gmail.readonly, mutating mailbox calls are recorded locally only (no gmail.modify/gmail.send)
    async def mark_as_read(
        self, access_token: str, message_id: str, is_read: bool = True, db: Any = None
    ) -> bool:
        return is_read

    async def apply_category(
        self, access_token: str, message_id: str, category: str, db: Any = None
    ) -> list[str]:
        return [category]

    async def apply_categories(
        self, access_token: str, message_id: str, categories: list[str], db: Any = None
    ) -> list[str]:
        return categories

    async def move_message(
        self, access_token: str, message_id: str, destination_folder: str, db: Any = None
    ) -> str:
        return destination_folder

    async def get_attachments_metadata(
        self, access_token: str, message_id: str, db: Any = None
    ) -> list[EmailAttachment]:
        msg = await self.get_message(access_token, message_id)
        return msg.attachments

    async def list_recent_or_delta(
        self, access_token: str, delta_link: Optional[str] = None, db: Any = None
    ) -> tuple[list[EmailMessageData], Optional[str]]:
        msgs, _ = await self.list_messages(access_token, folder="inbox", page_size=25)
        profile = await self.get_profile(access_token)
        return msgs, profile.get("history_id") or delta_link

    async def create_subscription(
        self, access_token: str, notification_url: str, client_state: str
    ) -> GmailWatchSubscription:
        settings = get_settings()
        if not settings.gmail_pubsub_topic:
            raise RuntimeError("GMAIL_PUBSUB_TOPIC is not configured")
        history_id, exp = await self.watch_mailbox(access_token, settings.gmail_pubsub_topic)
        return GmailWatchSubscription(
            subscription_id=f"gmail-watch:{history_id}",
            resource=settings.gmail_pubsub_topic,
            change_type="messageAdded",
            expiration_datetime=exp,
            notification_url=notification_url,
        )

    async def renew_subscription(
        self, access_token: str, subscription_id: str
    ) -> GmailWatchSubscription:
        return await self.create_subscription(access_token, "", "")

    async def create_gmail_draft(
        self,
        access_token: str,
        thread_id: Optional[str],
        in_reply_to: Optional[str],
        to_recipients: list[str],
        cc_recipients: list[str],
        subject: str,
        body_text: str,
    ) -> str:
        raw = _build_mime_raw(
            to_recipients=to_recipients,
            cc_recipients=cc_recipients,
            subject=subject,
            body_text=body_text,
            in_reply_to=in_reply_to,
        )
        message_obj: dict[str, Any] = {"raw": raw}
        if thread_id:
            message_obj["threadId"] = thread_id
        data = await self._request(
            "POST",
            f"{GMAIL_BASE}/drafts",
            access_token,
            json_body={"message": message_obj},
        )
        return str(data["id"])

    async def update_gmail_draft(
        self,
        access_token: str,
        draft_id: str,
        thread_id: Optional[str],
        in_reply_to: Optional[str],
        to_recipients: list[str],
        cc_recipients: list[str],
        subject: str,
        body_text: str,
    ) -> str:
        raw = _build_mime_raw(
            to_recipients=to_recipients,
            cc_recipients=cc_recipients,
            subject=subject,
            body_text=body_text,
            in_reply_to=in_reply_to,
        )
        message_obj: dict[str, Any] = {"raw": raw}
        if thread_id:
            message_obj["threadId"] = thread_id
        data = await self._request(
            "PUT",
            f"{GMAIL_BASE}/drafts/{draft_id}",
            access_token,
            json_body={"id": draft_id, "message": message_obj},
        )
        return str(data.get("id", draft_id))

    async def send_gmail_message(
        self,
        access_token: str,
        thread_id: Optional[str],
        in_reply_to: Optional[str],
        to_recipients: list[str],
        cc_recipients: list[str],
        subject: str,
        body_text: str,
        draft_id: Optional[str] = None,
    ) -> dict[str, Any]:
        if draft_id:
            await self.update_gmail_draft(
                access_token=access_token,
                draft_id=draft_id,
                thread_id=thread_id,
                in_reply_to=in_reply_to,
                to_recipients=to_recipients,
                cc_recipients=cc_recipients,
                subject=subject,
                body_text=body_text,
            )
            return await self._request(
                "POST",
                f"{GMAIL_BASE}/drafts/send",
                access_token,
                json_body={"id": draft_id},
            )

        raw = _build_mime_raw(
            to_recipients=to_recipients,
            cc_recipients=cc_recipients,
            subject=subject,
            body_text=body_text,
            in_reply_to=in_reply_to,
        )
        payload: dict[str, Any] = {"raw": raw}
        if thread_id:
            payload["threadId"] = thread_id
        return await self._request(
            "POST",
            f"{GMAIL_BASE}/messages/send",
            access_token,
            json_body=payload,
        )

    async def get_sent_message_status(
        self, access_token: str, gmail_message_id: str
    ) -> dict[str, Any]:
        data = await self._request(
            "GET",
            f"{GMAIL_BASE}/messages/{gmail_message_id}",
            access_token,
            params={"format": "metadata"},
        )
        return {
            "id": data.get("id"),
            "thread_id": data.get("threadId"),
            "label_ids": data.get("labelIds", []),
        }

    async def create_draft_reply(
        self,
        access_token: str,
        in_reply_to_message_id: str,
        to_recipients: list[str],
        cc_recipients: list[str],
        subject: str,
        body_text: str,
    ) -> str:
        return await self.create_gmail_draft(
            access_token=access_token,
            thread_id=None,
            in_reply_to=in_reply_to_message_id,
            to_recipients=to_recipients,
            cc_recipients=cc_recipients,
            subject=subject,
            body_text=body_text,
        )

    async def send_mail(
        self,
        access_token: str,
        to_recipients: list[str],
        cc_recipients: list[str],
        subject: str,
        body_text: str,
        draft_id: Optional[str] = None,
    ) -> bool:
        res = await self.send_gmail_message(
            access_token=access_token,
            thread_id=None,
            in_reply_to=None,
            to_recipients=to_recipients,
            cc_recipients=cc_recipients,
            subject=subject,
            body_text=body_text,
            draft_id=draft_id,
        )
        return bool(res.get("id"))

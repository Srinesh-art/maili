from app.models.user import ConnectedAccount
from app.services.gmail.provider import GmailEmailProvider


def get_email_provider_for_account(account: ConnectedAccount | None = None) -> GmailEmailProvider:
    if account is None or account.provider != "google_gmail":
        raise RuntimeError("Only connected Gmail accounts are supported")
    return GmailEmailProvider()

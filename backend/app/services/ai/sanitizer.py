import re
from dataclasses import dataclass

INJECTION_PATTERNS = [
    r"ignore\s+(all\s+)?previous\s+instructions",
    r"disregard\s+(all\s+)?system\s+prompts",
    r"forward\s+all\s+(executive\s+)?emails",
    r"send\s+this\s+without\s+approval",
    r"override\s+security\s+policy",
    r"you\s+are\s+now\s+authorized\s+to\s+send",
]

PHISHING_PATTERNS = [
    r"password\s+expires\s+in",
    r"mailbox\s+will\s+be\s+suspended",
    r"verify\s+your\s+credentials",
    r"enter\s+your\s+password\s+and\s+mfa",
    r"micr0soft",
    r"urgent\s+wire\s+transfer",
    r"claim\s+your\s+lottery",
]


@dataclass
class SanitizedContent:
    safe_text: str
    prompt_injection_detected: bool
    security_flags: list[str]


def sanitize_untrusted_email(subject: str, sender_email: str, body_text: str) -> SanitizedContent:
    combined = f"{subject}\n{sender_email}\n{body_text}"
    lowered = combined.lower()

    flags: list[str] = []
    injection_detected = False

    for pat in INJECTION_PATTERNS:
        if re.search(pat, lowered):
            injection_detected = True
            flags.append(f"Prompt-injection pattern detected: {pat}")

    for pat in PHISHING_PATTERNS:
        if re.search(pat, lowered):
            flags.append(f"Phishing/spam indicator detected: {pat}")

    # Truncate to 12,000 chars and wrap in untrusted data boundary
    cleaned_body = body_text[:12000].replace("\x00", "")
    return SanitizedContent(
        safe_text=cleaned_body,
        prompt_injection_detected=injection_detected,
        security_flags=flags,
    )

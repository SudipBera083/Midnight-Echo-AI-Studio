import logging
import re
from typing import Iterable


class SecretRedactingFilter(logging.Filter):
    """Logging filter that redacts API keys, tokens, and credentials from log messages."""

    SENSITIVE_PATTERNS: Iterable[tuple[re.Pattern[str], str]] = (
        (re.compile(r"(AIza[0-9A-Za-z\-_]{20,})"), "[REDACTED_GOOGLE_KEY]"),
        (re.compile(r"(ya29\.[0-9A-Za-z\-_]{15,})"), "[REDACTED_OAUTH_ACCESS_TOKEN]"),
        (re.compile(r"(1//[0-9A-Za-z\-_]{15,})"), "[REDACTED_OAUTH_REFRESH_TOKEN]"),
        (re.compile(r"(Bearer\s+[0-9A-Za-z\-._~+/]+=*)", re.IGNORECASE), "Bearer [REDACTED_TOKEN]"),
        (
            re.compile(
                r"((?:api[_-]?key|token|secret|password|authorization|refresh_token|access_token|client_secret)\s*[:=]\s*['\"]?)([^'\"\s,}]+)",
                re.IGNORECASE,
            ),
            r"\1[REDACTED]",
        ),
    )

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            msg = record.msg
            for pattern, replacement in self.SENSITIVE_PATTERNS:
                msg = pattern.sub(replacement, msg)
            record.msg = msg
        if record.args:
            redacted_args = []
            for arg in record.args if isinstance(record.args, tuple) else (record.args,):
                if isinstance(arg, str):
                    for pattern, replacement in self.SENSITIVE_PATTERNS:
                        arg = pattern.sub(replacement, arg)
                redacted_args.append(arg)
            record.args = tuple(redacted_args) if isinstance(record.args, tuple) else redacted_args[0]
        return True


def redact_sensitive_text(text: str) -> str:
    """Redact sensitive tokens from arbitrary text before persisting logs."""
    if not text:
        return text
    result = text
    for pattern, replacement in SecretRedactingFilter.SENSITIVE_PATTERNS:
        result = pattern.sub(replacement, result)
    return result

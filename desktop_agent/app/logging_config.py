from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
import re

SENSITIVE_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(?i)(authorization\s*[:=]\s*bearer\s+)[^\s,;\"']+"), r"\1[REDACTED]"),
    (re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._\-]{10,}"), r"\1[REDACTED]"),
    (re.compile(r"(?i)(cookie\s*[:=]\s*)[^\r\n;]+"), r"\1[REDACTED]"),
    (re.compile(r"(?i)(set-cookie\s*[:=]\s*)[^\r\n;]+"), r"\1[REDACTED]"),
    (re.compile(r"(?i)(password|passwd|secret|token|sessionid|csrftoken)\s*[:=]\s*[^\s,;\"']+"), r"\1=[REDACTED]"),
    (re.compile(r"\bAIza[0-9A-Za-z\-_]{10,}\b"), "[REDACTED_API_KEY]"),
    (re.compile(r"\bsk-[0-9A-Za-z\-_]{10,}\b"), "[REDACTED_TOKEN]"),
    (re.compile(r"\bya29\.[0-9A-Za-z\-_]+\b"), "[REDACTED_OAUTH_TOKEN]"),
)


def redact_text(value: str) -> str:
    """Redact passwords, tokens, cookies, and authorization headers from log text."""
    text = str(value or "")
    for pattern, repl in SENSITIVE_PATTERNS:
        text = pattern.sub(repl, text)
    return text


class SecretRedactingFilter(logging.Filter):
    """Logging filter that redacts sensitive values in log records."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = redact_text(record.msg)
        if record.args:
            if isinstance(record.args, tuple):
                record.args = tuple(redact_text(a) if isinstance(a, str) else a for a in record.args)
            elif isinstance(record.args, dict):
                record.args = {
                    k: (redact_text(v) if isinstance(v, str) else v) for k, v in record.args.items()
                }
        return True


def configure_logging(log_dir: Path, level: int = logging.INFO) -> logging.Logger:
    """Configure timestamped structured logging with secret redaction."""
    log_dir.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger("midnight_echo_desktop_agent")
    logger.setLevel(level)
    logger.handlers.clear()

    fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    redactor = SecretRedactingFilter()

    stream_handler = logging.StreamHandler()
    stream_handler.setFormatter(fmt)
    stream_handler.addFilter(redactor)
    logger.addHandler(stream_handler)

    file_handler = RotatingFileHandler(
        log_dir / "desktop_agent.log",
        maxBytes=5 * 1024 * 1024,
        backupCount=3,
        encoding="utf-8",
    )
    file_handler.setFormatter(fmt)
    file_handler.addFilter(redactor)
    logger.addHandler(file_handler)
    return logger

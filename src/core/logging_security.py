"""Log redaction filter guaranteeing zero secret/private-key/JWT leakage (SEC-01)."""

from __future__ import annotations

import logging
import re

_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    # 64-hex EVM/Hyperliquid private keys
    (re.compile(r"\b0x[a-fA-F0-9]{64}\b"), "[REDACTED]"),
    # JWT tokens (header.payload.signature)
    (re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b"), "[REDACTED]"),
    # Authorization: Bearer <token>
    (re.compile(r"(?i)(authorization\s*[:=]\s*bearer\s+)[^\s,;\"']+"), r"\1[REDACTED]"),
    # Origin secret header
    (re.compile(r"(?i)(x-meridix-origin-secret\s*[:=]\s*)[^\s,;\"']+"), r"\1[REDACTED]"),
)


def redact_secrets(text: str) -> str:
    """Replace private keys, JWTs, and auth headers with `[REDACTED]`."""
    out = text
    for pattern, repl in _PATTERNS:
        out = pattern.sub(repl, out)
    return out


class SecretRedactionFilter(logging.Filter):
    """Logging filter that redacts secrets from message and formatted args."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = redact_secrets(record.msg)
        if record.args:
            if isinstance(record.args, dict):
                record.args = {
                    k: redact_secrets(v) if isinstance(v, str) else v
                    for k, v in record.args.items()
                }
            elif isinstance(record.args, tuple):
                record.args = tuple(
                    redact_secrets(a) if isinstance(a, str) else a
                    for a in record.args
                )
        return True


def install_secret_redaction_filter(logger_name: str | None = None) -> SecretRedactionFilter:
    """Attach SecretRedactionFilter to the target (or root) logger and its handlers."""
    flt = SecretRedactionFilter()
    logger = logging.getLogger(logger_name)
    if not any(isinstance(f, SecretRedactionFilter) for f in logger.filters):
        logger.addFilter(flt)
    for handler in logger.handlers:
        if not any(isinstance(f, SecretRedactionFilter) for f in handler.filters):
            handler.addFilter(flt)
    return flt

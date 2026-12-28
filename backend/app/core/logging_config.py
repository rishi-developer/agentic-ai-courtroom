"""Application logging: request/trial correlation and secret redaction."""
import json
import logging
import re
from datetime import datetime, timezone

from app.core.context import request_id_var, trial_id_var

_REDACTIONS = [
    # OpenAI-style API keys.
    (re.compile(r"sk-[A-Za-z0-9_\-]{8,}"), "sk-***REDACTED***"),
    # Authorization headers / bearer tokens.
    (re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._\-]+"), r"\1***REDACTED***"),
    # key=value or "key": "value" pairs for secret-looking names.
    (
        re.compile(
            r"(?i)([\"']?(?:api[_-]?key|password|secret|token|authorization)[\"']?\s*[:=]\s*[\"']?)"
            r"([^\s\"',}]+)"
        ),
        r"\1***REDACTED***",
    ),
]


def redact(text: str) -> str:
    for pattern, replacement in _REDACTIONS:
        text = pattern.sub(replacement, text)
    return text


class ContextFilter(logging.Filter):
    """Attach request and trial identifiers to every record."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = request_id_var.get() or "-"
        trial_id = trial_id_var.get()
        record.trial_id = trial_id if trial_id is not None else "-"
        return True


class RedactingFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        return redact(super().format(record))


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "ts": datetime.fromtimestamp(record.created, timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "request_id": getattr(record, "request_id", "-"),
            "trial_id": getattr(record, "trial_id", "-"),
        }
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return redact(json.dumps(payload, default=str))


_configured = False


def setup_logging(level: str = "INFO", fmt: str = "text") -> None:
    """Configure the root logger once. Safe to call repeatedly."""
    global _configured
    if _configured:
        return

    handler = logging.StreamHandler()
    handler.addFilter(ContextFilter())

    if fmt.lower() == "json":
        handler.setFormatter(JsonFormatter())
    else:
        handler.setFormatter(
            RedactingFormatter(
                "%(asctime)s %(levelname)s %(name)s "
                "[request_id=%(request_id)s trial_id=%(trial_id)s] %(message)s"
            )
        )

    root = logging.getLogger()
    root.addHandler(handler)
    root.setLevel(level.upper())

    # Per-request HTTP logging from the HTTP clients is noisy; LLM retries
    # are still logged by the OpenAI SDK ("Retrying request ...") and by
    # app.llm.openai_client.
    for noisy in ("httpx", "httpx2", "httpcore", "httpcore2"):
        logging.getLogger(noisy).setLevel(logging.WARNING)

    _configured = True

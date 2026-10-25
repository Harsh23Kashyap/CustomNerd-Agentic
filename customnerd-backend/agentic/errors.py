"""Error classification and the payload of the terminal SSE error event."""

from __future__ import annotations

import os
import re
import traceback
from typing import Any, Dict, Optional

_KEY_RE = re.compile(r"(sk-[A-Za-z0-9_\-*]{4,}|AIza[0-9A-Za-z_\-]{10,}|(?i:api[_-]?key)=[^&\s]+)")
_BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class AgentStepError(RuntimeError):
    """A controller step failed; `stage` names the step for the error event."""

    def __init__(self, stage: str, cause: BaseException):
        super().__init__(str(cause))
        self.stage = stage
        self.cause = cause


def redact(text: str) -> str:
    return _KEY_RE.sub("[redacted]", text or "")


def _root(exc: BaseException) -> BaseException:
    return exc.cause if isinstance(exc, AgentStepError) else exc


def classify_error(exc: BaseException) -> str:
    """Stable error type for clients: model_not_found, rate_limited, timeout, ..."""
    err = _root(exc)
    name = type(err).__name__
    status = getattr(err, "status_code", None)
    if name in ("APITimeoutError", "Timeout", "ReadTimeout", "TimeoutError") or isinstance(err, TimeoutError):
        return "timeout"
    if name == "RateLimitError" or status == 429:
        return "rate_limited"
    if name == "NotFoundError" or status == 404:
        return "model_not_found"
    if name in ("AuthenticationError", "PermissionDeniedError") or status in (401, 403):
        return "auth_error"
    if name == "APIConnectionError":
        return "connection_error"
    if name == "BadRequestError" or status == 400:
        return "bad_request"
    if isinstance(status, int) and status >= 500:
        return "upstream_error"
    if "OPENAI_API_KEY" in str(err) or "client not initialized" in str(err):
        return "missing_api_key"
    if name == "EmptyAnswerError":
        return "empty_answer"
    return "internal_error"


def is_fatal_model_error(exc: BaseException) -> bool:
    """Errors no retry or fallback can fix (wrong model, bad key, bad request)."""
    return classify_error(exc) in ("model_not_found", "auth_error", "bad_request", "missing_api_key")


def failing_stage_from_traceback(exc: BaseException) -> Optional[str]:
    """Innermost backend function on the traceback (not site-packages)."""
    stage = None
    for frame in traceback.extract_tb(exc.__traceback__):
        path = os.path.abspath(frame.filename)
        if path.startswith(_BACKEND_DIR) and "site-packages" not in path and os.sep + "venv" not in path:
            stage = frame.name
    return stage


def describe_pipeline_error(exc: BaseException, *, stage: Optional[str], session_id: str) -> Dict[str, Any]:
    err = _root(exc)
    message = redact(f"{type(err).__name__}: {err}")
    if len(message) > 500:
        message = message[:497] + "..."
    return {
        "type": classify_error(exc),
        "message": message,
        "stage": stage or "unknown",
        "session_id": session_id,
    }

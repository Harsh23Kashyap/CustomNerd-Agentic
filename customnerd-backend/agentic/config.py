"""Environment configuration for the agentic wrapper.

Every value is read per request (so /update_env_config changes apply without a
restart) and every bad value falls back to a safe default with one warning.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass, asdict
from typing import Optional

AGENT_MODES = ("off", "linear", "rule")
_warned: set = set()


def _warn_once(key: str, message: str) -> None:
    if key not in _warned:
        _warned.add(key)
        logging.warning(message)


def _clean(raw: Optional[str]) -> str:
    return (raw or "").strip().strip('"').strip("'").strip()


def resolve_agent_mode(override: Optional[str] = None) -> str:
    """off | linear | rule. Per-request override wins over AGENT_MODE env.

    Missing/empty means "off" (the original pipeline). An invalid value also
    means "off", with a warning, so a typo can never change behaviour silently.
    """
    for source, raw in (("agent_mode form field", override), ("AGENT_MODE", os.getenv("AGENT_MODE"))):
        value = _clean(raw).lower()
        if not value:
            continue
        if value in AGENT_MODES:
            return value
        _warn_once(f"{source}={value!r}", f"{source}={value!r} is not one of {AGENT_MODES}; using 'off'")
        return "off"
    return "off"


def _env_int(name: str, default: int, minimum: int, maximum: int) -> int:
    raw = _clean(os.getenv(name))
    if not raw:
        return default
    try:
        value = int(float(raw))
    except (ValueError, OverflowError):  # OverflowError: inf, -inf, 1e400
        _warn_once(f"{name}={raw!r}", f"{name}={raw!r} is not a number; using {default}")
        return default
    if value < minimum or value > maximum:
        clamped = min(max(value, minimum), maximum)
        _warn_once(f"{name}={raw!r}", f"{name}={raw!r} is outside [{minimum}, {maximum}]; using {clamped}")
        return clamped
    return value


def _env_bool(name: str, default: bool) -> bool:
    raw = _clean(os.getenv(name)).lower()
    if not raw:
        return default
    if raw in ("1", "true", "yes", "on"):
        return True
    if raw in ("0", "false", "no", "off"):
        return False
    _warn_once(f"{name}={raw!r}", f"{name}={raw!r} is not a boolean; using {default}")
    return default


@dataclass(frozen=True)
class AgentConfig:
    max_steps: int = 12             # controller actions per request (hard loop guard)
    max_llm_calls: int = 60         # LLM calls per request (budget cap)
    max_total_tokens: int = 200_000  # prompt+completion tokens per request (soft cap, checked between steps)
    max_seconds: int = 900          # wall clock per request, checked between steps
    max_search_attempts: int = 2    # 1 = no re-search
    max_question_chars: int = 2000
    fast_organize: bool = True      # map Entrez records without an LLM call
    url_enrich: str = "auto"        # auto | always | never   (rule mode only)
    min_abstract_chars: int = 200   # auto: enrich only articles with less than this

    @classmethod
    def from_env(cls) -> "AgentConfig":
        url_enrich = _clean(os.getenv("AGENT_URL_ENRICH")).lower() or "auto"
        if url_enrich not in ("auto", "always", "never"):
            _warn_once(f"AGENT_URL_ENRICH={url_enrich!r}", f"AGENT_URL_ENRICH={url_enrich!r} is invalid; using 'auto'")
            url_enrich = "auto"
        return cls(
            max_steps=_env_int("AGENT_MAX_STEPS", 12, 3, 100),
            max_llm_calls=_env_int("AGENT_MAX_LLM_CALLS", 60, 2, 10_000),
            max_total_tokens=_env_int("AGENT_MAX_TOTAL_TOKENS", 200_000, 1_000, 50_000_000),
            max_seconds=_env_int("AGENT_MAX_SECONDS", 900, 10, 86_400),
            max_search_attempts=_env_int("AGENT_MAX_SEARCH_ATTEMPTS", 2, 1, 5),
            max_question_chars=_env_int("AGENT_MAX_QUESTION_CHARS", 2000, 20, 100_000),
            fast_organize=_env_bool("AGENT_FAST_ORGANIZE", True),
            url_enrich=url_enrich,
            min_abstract_chars=_env_int("AGENT_MIN_ABSTRACT_CHARS", 200, 0, 100_000),
        )

    def as_dict(self) -> dict:
        return asdict(self)

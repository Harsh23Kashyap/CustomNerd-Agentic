import os
import math
import threading
import time
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Dict, Optional

import tiktoken


_ENC = tiktoken.get_encoding("cl100k_base")
_LOCK = threading.Lock()
_REQUEST_ID_CTX: ContextVar[Optional[str]] = ContextVar("benchmark_request_id", default=None)
_LIFECYCLE_STAGE_CTX: ContextVar[Optional[str]] = ContextVar("benchmark_lifecycle_stage", default=None)
_REQUESTS: Dict[str, Dict[str, Any]] = {}


# Estimated USD pricing per 1K tokens (input/output).
_PRICING_PER_1K = {
    "openai": {
        "gpt-4-turbo": {"input": 0.01, "output": 0.03},
        "gpt-4o-mini": {"input": 0.00015, "output": 0.0006},
        "gpt-3.5-turbo-0125": {"input": 0.0005, "output": 0.0015},
    },
    "anthropic": {
        "claude-sonnet-4-5-20250929": {"input": 0.003, "output": 0.015},
        "claude-haiku-4-5": {"input": 0.0008, "output": 0.004},
    },
    "gemini": {
        "gemini-2.5-flash": {"input": 0.00035, "output": 0.00105},
    },
    "ollama": {
        "__default__": {"input": 0.0, "output": 0.0},
    },
}

LIFECYCLE_ORDER = [
    "Question Start",
    "Query Generation",
    "Query Cleaning",
    "Retrieval",
    "Reranking",
    "Final Answer",
    "Question End",
]


def _is_truthy(raw: str) -> bool:
    return str(raw or "").strip().lower() in {"1", "true", "yes", "on"}


def is_benchmark_mode() -> bool:
    # Optional global switch; request-level benchmark_mode is still authoritative.
    return _is_truthy(os.getenv("CLOUDNERD_BENCHMARK_MODE", "0"))


def _estimate_tokens(text: str) -> int:
    if not text:
        return 0
    try:
        return len(_ENC.encode(text))
    except Exception:
        return max(1, int(len(text.split()) * 1.3))


def _normalize_usage_with_sources(usage: Any):
    """Keep legacy normalized counts while identifying their supplied sources.

    provider_reported means a supplied nonnegative value was normalized. It
    does not verify that the provider counted every token or billed that value.
    """
    def read(name):
        return usage.get(name) if isinstance(usage, dict) else getattr(usage, name, None)

    def pick(names):
        # Preserve legacy first-truthy alias precedence, including explicit
        # zero falling through to another supplied alias when one is nonzero.
        zero = None
        for name in names:
            value = read(name)
            if value:
                return value
            if value is not None and zero is None:
                zero = value
        return zero

    def normalize(raw):
        try:
            number = int(raw)
        except (TypeError, ValueError, OverflowError):
            try:
                number = int(float(raw))
            except (TypeError, ValueError, OverflowError):
                return 0, 'unavailable'
        return number, 'provider_reported' if number >= 0 else 'unavailable'

    input_tokens, input_source = normalize(pick(('prompt_tokens', 'input_tokens', 'prompt_token_count')))
    output_tokens, output_source = normalize(pick(('completion_tokens', 'output_tokens', 'candidates_token_count')))
    raw_total = pick(('total_tokens', 'total_token_count'))
    if raw_total:
        total_tokens, total_source = normalize(raw_total)
    else:
        total_tokens = input_tokens + output_tokens
        total_source = ('component_derived' if 'provider_reported' in (input_source, output_source)
                        else 'unavailable')
    return ({'input_tokens': max(0, input_tokens), 'output_tokens': max(0, output_tokens),
             'total_tokens': max(0, total_tokens)},
            {'input_tokens': input_source, 'output_tokens': output_source, 'total_tokens': total_source})


def _normalize_usage(usage: Any) -> Dict[str, int]:
    return _normalize_usage_with_sources(usage)[0]


def _resolve_rates(provider: str, model: str) -> Optional[Dict[str, float]]:
    p = (provider or "").strip().lower()
    m = (model or "").strip()
    models = _PRICING_PER_1K.get(p, {})
    if m in models:
        return models[m]
    for key, rates in models.items():
        if key != "__default__" and m.startswith(key):
            return rates
    return models.get("__default__")


def _new_request_state(request_id: str, question_id: Optional[str], retrieval_mode: Optional[str]) -> Dict[str, Any]:
    lifecycle = {
        stage: {
            "runtime_seconds": 0.0,
            "input_tokens": 0,
            "output_tokens": 0,
            "total_tokens": 0,
            "estimated_cost_usd": 0.0,
            "llm_calls_count": 0,
        }
        for stage in LIFECYCLE_ORDER
    }
    return {
        "request_id": request_id,
        "question_id": str(question_id) if question_id is not None else None,
        "retrieval_mode": retrieval_mode,
        "started_at": time.time(),
        "started_monotonic": time.monotonic(),
        "runtime_seconds": 0.0,
        "input_tokens": 0,
        "output_tokens": 0,
        "total_tokens": 0,
        "estimated_cost_usd": 0.0,
        "llm_calls": [],
        "lifecycle": lifecycle,
    }


def _resolve_request_id(request_id: Optional[str]) -> Optional[str]:
    if request_id:
        return request_id
    return _REQUEST_ID_CTX.get()


def begin_request(
    request_id: str,
    *,
    question_id: Optional[str] = None,
    retrieval_mode: Optional[str] = None,
) -> None:
    with _LOCK:
        _REQUESTS[request_id] = _new_request_state(request_id, question_id, retrieval_mode)
    _REQUEST_ID_CTX.set(request_id)


def set_request_context(request_id: str) -> None:
    _REQUEST_ID_CTX.set(request_id)


def clear_request_context(request_id: Optional[str] = None) -> None:
    """Clear only the named active context; no argument clears unconditionally.

    Finalizing a different request must not erase the active request's
    telemetry attribution or current-context cancellation lookup.
    """
    if request_id is not None and _REQUEST_ID_CTX.get() != request_id:
        return
    _REQUEST_ID_CTX.set(None)
    _LIFECYCLE_STAGE_CTX.set(None)


def set_lifecycle_stage(stage: Optional[str]) -> None:
    _LIFECYCLE_STAGE_CTX.set(stage)


def clear_lifecycle_stage() -> None:
    _LIFECYCLE_STAGE_CTX.set(None)


def add_stage_runtime(stage: str, runtime_seconds: float, *, request_id: Optional[str] = None) -> None:
    try:
        duration = float(runtime_seconds)
    except (TypeError, ValueError, OverflowError):
        return
    if not math.isfinite(duration):
        return
    duration = max(0.0, duration)
    rid = _resolve_request_id(request_id)
    if not rid:
        return
    with _LOCK:
        state = _REQUESTS.get(rid)
        if state is None:
            return
        lifecycle = state.get("lifecycle", {})
        stage_entry = lifecycle.get(stage)
        previous = float(stage_entry.get("runtime_seconds", 0.0)) if stage_entry else 0.0
        total = previous + duration
        if not math.isfinite(total):
            return
        if stage_entry is None:
            stage_entry = {
                "runtime_seconds": 0.0,
                "input_tokens": 0,
                "output_tokens": 0,
                "total_tokens": 0,
                "estimated_cost_usd": 0.0,
                "llm_calls_count": 0,
            }
            lifecycle[stage] = stage_entry
        stage_entry["runtime_seconds"] = round(total, 6)


@contextmanager
def lifecycle_scope(stage: str, *, request_id: Optional[str] = None):
    rid = _resolve_request_id(request_id)
    if not rid:
        yield
        return
    prev_stage = _LIFECYCLE_STAGE_CTX.get()
    _LIFECYCLE_STAGE_CTX.set(stage)
    t0 = time.monotonic()
    try:
        yield
    finally:
        elapsed = max(0.0, time.monotonic() - t0)
        add_stage_runtime(stage, elapsed, request_id=rid)
        _LIFECYCLE_STAGE_CTX.set(prev_stage)


def set_retrieval_mode(retrieval_mode: str, *, request_id: Optional[str] = None) -> None:
    rid = _resolve_request_id(request_id)
    if not rid:
        return
    with _LOCK:
        state = _REQUESTS.get(rid)
        if state is not None:
            state["retrieval_mode"] = retrieval_mode


def record_llm_call(
    *,
    provider: str,
    model: str,
    usage: Any = None,
    stage: Optional[str] = None,
    prompt_text: Optional[str] = None,
    completion_text: Optional[str] = None,
    request_id: Optional[str] = None,
) -> None:
    try:
        rid = _resolve_request_id(request_id)
        if not rid:
            return
        with _LOCK:
            state = _REQUESTS.get(rid)
            if state is None:
                return

            tokens, token_sources = _normalize_usage_with_sources(usage)
            if tokens["input_tokens"] == 0 and prompt_text:
                tokens["input_tokens"] = _estimate_tokens(prompt_text)
                token_sources["input_tokens"] = "text_estimate"
            if tokens["output_tokens"] == 0 and completion_text:
                tokens["output_tokens"] = _estimate_tokens(completion_text)
                token_sources["output_tokens"] = "text_estimate"
            if tokens["total_tokens"] == 0:
                tokens["total_tokens"] = tokens["input_tokens"] + tokens["output_tokens"]
                if any(source != "unavailable" for source in token_sources.values()):
                    token_sources["total_tokens"] = "component_derived"

            configured_rates = _resolve_rates(provider, model)
            pricing_known = configured_rates is not None
            rates = configured_rates or {"input": 0.0, "output": 0.0}
            cost_estimate_error = None
            try:
                call_cost = (
                    (tokens["input_tokens"] / 1000.0) * rates["input"]
                    + (tokens["output_tokens"] / 1000.0) * rates["output"]
                )
                if not math.isfinite(call_cost + state["estimated_cost_usd"]):
                    raise OverflowError("cost estimate is not finite")
            except OverflowError:
                # Preserve the completed call and its integer token counts.
                # Keep the numeric subtotal JSON-safe without claiming a full
                # estimate when floating-point USD arithmetic cannot hold it.
                call_cost = 0.0
                cost_estimate_error = "numeric_overflow"
            lifecycle_stage = _LIFECYCLE_STAGE_CTX.get() or "Unscoped"

            state["input_tokens"] += tokens["input_tokens"]
            state["output_tokens"] += tokens["output_tokens"]
            state["total_tokens"] += tokens["total_tokens"]
            state["estimated_cost_usd"] += call_cost
            state["llm_calls"].append(
                {
                    "timestamp": time.time(),
                    "provider": provider,
                    "model": model,
                    "stage": stage or "unspecified",
                    "lifecycle_stage": lifecycle_stage,
                    "input_tokens": tokens["input_tokens"],
                    "output_tokens": tokens["output_tokens"],
                    "total_tokens": tokens["total_tokens"],
                    "estimated_cost_usd": round(call_cost, 8),
                    "pricing_known": pricing_known,
                    "token_sources": token_sources,
                    "cost_estimate_error": cost_estimate_error,
                }
            )
            lifecycle = state.get("lifecycle", {})
            if lifecycle_stage not in lifecycle:
                lifecycle[lifecycle_stage] = {
                    "runtime_seconds": 0.0,
                    "input_tokens": 0,
                    "output_tokens": 0,
                    "total_tokens": 0,
                    "estimated_cost_usd": 0.0,
                    "llm_calls_count": 0,
                }
            lifecycle_stage_entry = lifecycle[lifecycle_stage]
            lifecycle_stage_entry["input_tokens"] += tokens["input_tokens"]
            lifecycle_stage_entry["output_tokens"] += tokens["output_tokens"]
            lifecycle_stage_entry["total_tokens"] += tokens["total_tokens"]
            lifecycle_stage_entry["estimated_cost_usd"] += call_cost
            lifecycle_stage_entry["llm_calls_count"] += 1
    except Exception:
        # Never interrupt model execution due to telemetry.
        return


def get_request_usage(request_id: Optional[str]) -> Optional[Dict[str, int]]:
    """Read-only running totals for an active request (None if not tracked).

    Used by the agentic controller for budget caps; does not change state.
    """
    if not request_id:
        return None
    with _LOCK:
        state = _REQUESTS.get(request_id)
        if state is None:
            return None
        return {
            "llm_calls": len(state.get("llm_calls", [])),
            "input_tokens": int(state.get("input_tokens", 0)),
            "output_tokens": int(state.get("output_tokens", 0)),
            "total_tokens": int(state.get("total_tokens", 0)),
        }


def finalize_request(request_id: str) -> Dict[str, Any]:
    with _LOCK:
        state = _REQUESTS.get(request_id)
        if state is None:
            return {
                "question_id": None,
                "retrieval_mode": None,
                "runtime_seconds": 0.0,
                "input_tokens": 0,
                "output_tokens": 0,
                "total_tokens": 0,
                "estimated_cost_usd": 0.0,
                "llm_calls": [],
                "cost_estimate_complete": False,
                "token_counts_provider_only": False,
                "estimated_token_calls_count": 0,
                "unavailable_token_calls_count": 0,
                "unpriced_llm_calls_count": 0,
                "uncosted_llm_calls_count": 0,
                "lifecycle": {},
            }
        finished_monotonic = time.monotonic()
        # Legacy in-process state may lack the private monotonic origin. We
        # cannot reconstruct its duration from a wall clock: report zero rather
        # than raise or mix clock domains. One clock read keeps that fallback
        # exactly zero without adding a synthetic elapsed interval.
        started_monotonic = state.get("started_monotonic", finished_monotonic)
        state["runtime_seconds"] = round(
            max(0.0, finished_monotonic - started_monotonic), 3
        )
        lifecycle = state.get("lifecycle", {})
        for stage_name, stage_data in lifecycle.items():
            stage_data["runtime_seconds"] = round(float(stage_data.get("runtime_seconds", 0.0)), 6)
            stage_data["estimated_cost_usd"] = round(float(stage_data.get("estimated_cost_usd", 0.0)), 8)
        finalized = {
            "question_id": state.get("question_id"),
            "retrieval_mode": state.get("retrieval_mode"),
            "runtime_seconds": state.get("runtime_seconds", 0.0),
            "input_tokens": int(state.get("input_tokens", 0)),
            "output_tokens": int(state.get("output_tokens", 0)),
            "total_tokens": int(state.get("total_tokens", 0)),
            "estimated_cost_usd": round(float(state.get("estimated_cost_usd", 0.0)), 8),
            "llm_calls": list(state.get("llm_calls", [])),
            # Provenance of saved counts only, not correctness or billing proof.
            "token_counts_provider_only": bool(state.get("llm_calls")) and all(
                all(call["token_sources"][field] == "provider_reported"
                    for field in ("input_tokens", "output_tokens"))
                and call["token_sources"]["total_tokens"] in ("provider_reported", "component_derived")
                for call in state.get("llm_calls", [])
            ),
            "estimated_token_calls_count": sum(
                "text_estimate" in call["token_sources"].values() for call in state.get("llm_calls", [])
            ),
            "unavailable_token_calls_count": sum(
                "unavailable" in call["token_sources"].values() for call in state.get("llm_calls", [])
            ),
            # Coverage of this static estimate, not a current tariff or bill.
            "cost_estimate_complete": bool(state.get("llm_calls")) and all(
                call.get("pricing_known", False) and not call.get("cost_estimate_error")
                for call in state.get("llm_calls", [])
            ),
            "uncosted_llm_calls_count": sum(
                bool(call.get("cost_estimate_error")) for call in state.get("llm_calls", [])
            ),
            "unpriced_llm_calls_count": sum(
                not call.get("pricing_known", False) for call in state.get("llm_calls", [])
            ),
            "lifecycle": lifecycle,
        }
        _REQUESTS.pop(request_id, None)
    clear_request_context(request_id)
    return finalized


# --------------------------------------------------------------------------- #
# Request cancellation (client disconnect).                                   #
# A request is "watched" from the moment its POST is accepted. When its SSE    #
# client goes away before a terminal event, main.py calls cancel_request();   #
# every later model call made under that request id raises RequestCancelled   #
# instead of reaching the provider. Calls already in flight finish.           #
# --------------------------------------------------------------------------- #
class RequestCancelled(BaseException):
    """The client for this request disconnected; stop spending on it.

    A BaseException (like KeyboardInterrupt) on purpose: the pipeline wraps
    per-article model calls in broad ``except Exception`` handlers that would
    otherwise swallow it and move on to the next paid call.
    """

    def __init__(self, request_id: Optional[str] = None):
        super().__init__(f"request {request_id} cancelled: client disconnected")
        self.request_id = request_id


_CANCEL_LOCK = threading.Lock()
_CANCEL_WATCHED: set = set()
_CANCELLED: set = set()


def watch_request_cancellation(request_id: str) -> None:
    """Start honouring cancel_request() for this request id."""
    if not request_id:
        return
    with _CANCEL_LOCK:
        _CANCEL_WATCHED.add(request_id)
        _CANCELLED.discard(request_id)


def cancel_request(request_id: str) -> bool:
    """Mark a watched request cancelled. Returns False if it is not watched."""
    if not request_id:
        return False
    with _CANCEL_LOCK:
        if request_id not in _CANCEL_WATCHED:
            return False
        _CANCELLED.add(request_id)
        return True


def is_request_cancelled(request_id: Optional[str] = None) -> bool:
    rid = _resolve_request_id(request_id)
    if not rid:
        return False
    with _CANCEL_LOCK:
        return rid in _CANCELLED


def raise_if_request_cancelled(request_id: Optional[str] = None) -> None:
    """Raise RequestCancelled if the (current-context) request was cancelled."""
    rid = _resolve_request_id(request_id)
    if rid and is_request_cancelled(rid):
        raise RequestCancelled(rid)


def release_request_cancellation(request_id: str) -> None:
    """Forget a finished request (called when its background task ends)."""
    with _CANCEL_LOCK:
        _CANCEL_WATCHED.discard(request_id)
        _CANCELLED.discard(request_id)

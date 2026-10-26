"""Unit tests for request cancellation (client disconnect) and the OpenAI guard."""

from __future__ import annotations

import threading
import uuid

import pytest

from benchmarking import telemetry as T
import openai_executions as oe


@pytest.fixture
def rid():
    r = f"cancel-{uuid.uuid4()}"
    yield r
    T.release_request_cancellation(r)
    T.clear_request_context(r)


def test_cancel_requires_watch(rid):
    assert T.cancel_request(rid) is False
    assert not T.is_request_cancelled(rid)
    T.raise_if_request_cancelled(rid)  # no-op


def test_watch_cancel_raise_release(rid):
    T.watch_request_cancellation(rid)
    assert not T.is_request_cancelled(rid)
    assert T.cancel_request(rid) is True
    assert T.is_request_cancelled(rid)
    with pytest.raises(T.RequestCancelled) as ei:
        T.raise_if_request_cancelled(rid)
    assert ei.value.request_id == rid
    T.release_request_cancellation(rid)
    assert not T.is_request_cancelled(rid)
    assert T.cancel_request(rid) is False  # released: later disconnects are ignored


def test_rewatch_clears_stale_cancel(rid):
    T.watch_request_cancellation(rid)
    T.cancel_request(rid)
    T.watch_request_cancellation(rid)
    assert not T.is_request_cancelled(rid)


def test_context_request_id_is_used(rid):
    T.watch_request_cancellation(rid)
    T.cancel_request(rid)
    T.set_request_context(rid)
    with pytest.raises(T.RequestCancelled):
        T.raise_if_request_cancelled()
    T.clear_request_context(rid)
    T.raise_if_request_cancelled()  # no context -> nothing to cancel


def test_other_requests_unaffected(rid):
    other = f"{rid}-other"
    T.watch_request_cancellation(rid)
    T.watch_request_cancellation(other)
    try:
        T.cancel_request(rid)
        T.raise_if_request_cancelled(other)
    finally:
        T.release_request_cancellation(other)


def test_request_cancelled_escapes_broad_except_exception(rid):
    T.watch_request_cancellation(rid)
    T.cancel_request(rid)
    with pytest.raises(T.RequestCancelled):
        try:
            T.raise_if_request_cancelled(rid)
        except Exception:  # the pipeline's per-article handlers look like this
            pytest.fail("RequestCancelled must not be an Exception subclass")


class _CountingClient:
    def __init__(self):
        self.calls = 0
        outer = self

        class _Completions:
            def create(self, **kw):
                outer.calls += 1
                raise AssertionError("model must not be called for a cancelled request")

        class _Chat:
            completions = _Completions()

        self.chat = _Chat()


@pytest.fixture
def counting_client(monkeypatch):
    c = _CountingClient()
    monkeypatch.setattr(oe, "client", c)
    return c


def test_openai_guard_blocks_call_for_cancelled_request(rid, counting_client):
    T.watch_request_cancellation(rid)
    T.cancel_request(rid)
    T.set_request_context(rid)
    with pytest.raises(T.RequestCancelled):
        oe._chat_completions_create(messages=[{"role": "user", "content": "hi"}])
    with pytest.raises(T.RequestCancelled):
        oe._create_chat_completion(stage="t", messages=[{"role": "user", "content": "hi"}])
    assert counting_client.calls == 0


def test_retryable_call_does_not_swallow_cancel(rid, counting_client):
    T.watch_request_cancellation(rid)
    T.cancel_request(rid)
    T.set_request_context(rid)
    with pytest.raises(T.RequestCancelled):
        oe._retryable_openai_call(messages=[{"role": "user", "content": "hi"}])
    assert counting_client.calls == 0


def test_guard_in_worker_thread_uses_that_threads_context(rid, counting_client):
    # Pool workers call set_request_context(request_id) themselves (helper_functions).
    T.watch_request_cancellation(rid)
    T.cancel_request(rid)
    seen = []

    def worker():
        T.set_request_context(rid)
        try:
            oe._chat_completions_create(messages=[{"role": "user", "content": "hi"}])
        except T.RequestCancelled:
            seen.append("cancelled")

    t = threading.Thread(target=worker)
    t.start()
    t.join(5)
    assert seen == ["cancelled"] and counting_client.calls == 0


def test_uncancelled_request_reaches_model(rid, monkeypatch):
    class _Ok:
        class chat:
            class completions:
                @staticmethod
                def create(**kw):
                    return "ok"
    monkeypatch.setattr(oe, "client", _Ok())
    T.watch_request_cancellation(rid)
    T.set_request_context(rid)
    assert oe._chat_completions_create(messages=[{"role": "user", "content": "hi"}]) == "ok"

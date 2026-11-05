"""Non-finite OPENAI_* numbers fall back to the SDK default; finished sessions do not leak disconnect ids."""
import asyncio
import os
import sys

import pytest

BACKEND = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
if BACKEND not in sys.path:
    sys.path.insert(0, BACKEND)
os.environ.setdefault("OPENAI_API_KEY", "test-placeholder-not-a-key")


@pytest.mark.parametrize("raw", ["nan", "NaN", "inf", "-inf", "Infinity", "1e400", "-1e400", "0", "-1", "abc"])
def test_timeout_env_rejects_non_finite_and_non_positive(monkeypatch, raw):
    import openai_executions as oe
    monkeypatch.setenv("OPENAI_TIMEOUT_SECONDS", raw)
    assert oe._positive_number_env("OPENAI_TIMEOUT_SECONDS", float) is None


@pytest.mark.parametrize("raw,expected", [("2", 2.0), ("0.5", 0.5), ("120", 120.0)])
def test_timeout_env_accepts_finite_positive(monkeypatch, raw, expected):
    import openai_executions as oe
    monkeypatch.setenv("OPENAI_TIMEOUT_SECONDS", raw)
    assert oe._positive_number_env("OPENAI_TIMEOUT_SECONDS", float) == expected


def test_max_retries_env_int_unchanged(monkeypatch):
    import openai_executions as oe
    monkeypatch.setenv("OPENAI_MAX_RETRIES", "0")
    assert oe._positive_number_env("OPENAI_MAX_RETRIES", int) == 0
    monkeypatch.setenv("OPENAI_MAX_RETRIES", "inf")
    assert oe._positive_number_env("OPENAI_MAX_RETRIES", int) is None


def _disconnect_after_one_event(main, telemetry, sid, run_finished):
    async def go():
        main.update_queues[sid] = asyncio.Queue()
        telemetry.watch_request_cancellation(sid)
        if run_finished:  # what the run's own finally block does
            main._disconnected_sessions.discard(sid)
            telemetry.release_request_cancellation(sid)
        await main.update_queues[sid].put("progress")
        gen = main.event_generator(sid)
        await gen.__anext__()
        await gen.aclose()
    asyncio.run(go())


def test_disconnect_after_run_finished_leaves_no_id_behind():
    import main
    from benchmarking import telemetry
    sid = "hygiene-finished"
    _disconnect_after_one_event(main, telemetry, sid, run_finished=True)
    assert sid not in main._disconnected_sessions
    assert not telemetry.is_request_cancelled(sid)


def test_disconnect_during_run_still_cancels_and_marks_session():
    import main
    from benchmarking import telemetry
    sid = "hygiene-active"
    try:
        _disconnect_after_one_event(main, telemetry, sid, run_finished=False)
        assert sid in main._disconnected_sessions
        assert telemetry.is_request_cancelled(sid)
    finally:
        main._disconnected_sessions.discard(sid)
        telemetry.release_request_cancellation(sid)

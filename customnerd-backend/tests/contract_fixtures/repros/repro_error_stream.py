"""Offline repro: terminal error SSE sequence (wrapper branch).

Fictional failure message aligned with cloudnerd_example.json terminal_error_variant_contract.
"""
from __future__ import annotations

import asyncio
import ast
import json
import logging
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
FIXTURE = Path(__file__).resolve().parents[1] / "cloudnerd_example.json"
MAIN = ROOT / "main.py"
SOURCE_LINE = "main.py:474-478 (_TERMINAL_ERROR_KEY terminal error yields and closes)"

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def extracted(name: str, namespace: dict):
    source = MAIN.read_text(encoding="utf-8")
    node = next(
        n
        for n in ast.parse(source).body
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == name
    )
    exec(compile(ast.Module(body=[node], type_ignores=[]), f"main.py:{name}", "exec"), namespace)
    return namespace[name]


def contract_expected() -> dict:
    data = json.loads(FIXTURE.read_text(encoding="utf-8"))
    return data["sse_events"]["terminal_error_variant_contract"]


async def observe():
    fixture = contract_expected()
    err_msg = fixture["preceding_progress"]["payload_envelope"]["update"]
    terminal = fixture["payload_envelope"]["error"]
    terminal["session_id"] = "repro-session-offline"

    env = {
        "asyncio": asyncio,
        "json": json,
        "logging": logging,
        "update_queues": {},
        "SSE_IDLE_TIMEOUT_SECONDS": 60,
        "_TERMINAL_ERROR_KEY": "__terminal_error__",
        "cancel_request": lambda _sid: False,
        "_disconnected_sessions": set(),
    }
    gen = extracted("event_generator", env)
    sid = "repro-session-offline"
    g = gen(sid)

    events = []

    async def next_event(payload):
        task = asyncio.create_task(anext(g))
        await asyncio.sleep(0)
        await env["update_queues"][sid].put(payload)
        raw = await task
        return json.loads(raw["data"])

    events.append(await next_event(err_msg))
    events.append(await next_event({"__terminal_error__": terminal}))
    try:
        await asyncio.wait_for(anext(g), timeout=0.1)
        closed = False
    except (StopAsyncIteration, asyncio.TimeoutError):
        closed = True
    await g.aclose()
    return events, closed


def main():
    events, closed = asyncio.run(observe())
    expected = contract_expected()
    print("=== repro_error_stream.py ===")
    print(f"Source: {SOURCE_LINE}")
    print()
    print("CONTRACT EXPECTED:")
    print(f"  progress closes_stream={expected['preceding_progress']['closes_stream']}")
    print(f"  terminal closes_stream={expected['closes_stream']}")
    print(f"  terminal payload keys={list(expected['payload_envelope'].keys())}")
    print()
    print("OBSERVED:")
    for i, ev in enumerate(events):
        print(f"  event[{i}]={json.dumps(ev, ensure_ascii=False)}")
    print(f"  stream_closed_after_terminal_error={closed}")
    print()
    progress_ok = "update" in events[0] and events[0]["update"].startswith("ERROR:")
    terminal_ok = "error" in events[1] and events[1]["error"].get("type")
    print(
        f"Match progress envelope: {progress_ok}; "
        f"terminal error object: {terminal_ok}; "
        f"stream closed: {closed}"
    )
    return 0 if progress_ok and terminal_ok and closed else 1


if __name__ == "__main__":
    raise SystemExit(main())
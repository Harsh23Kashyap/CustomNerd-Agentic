"""Offline repro: invalid PMID JSON on POST (same fictional input as Jake fixture)."""
from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
FIXTURE = Path(__file__).resolve().parents[1] / "dietnerd_example.json"
SOURCE_LINE = "main.py:540 parsed_ids = json.loads(id_list) if id_list else []"

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def contract_expected() -> dict:
    data = json.loads(FIXTURE.read_text(encoding="utf-8"))
    return data["invalid_inputs"]["invalid_pmids_json"]


def observe_parse(bad_pmids: str):
    """Mirrors handler logic before background task."""
    id_list = bad_pmids
    try:
        parsed_ids = json.loads(id_list) if id_list else []
        return {"parsed_ids": parsed_ids, "exception": None}
    except Exception as exc:
        return {"parsed_ids": None, "exception": f"{type(exc).__name__}: {exc}"}


def observe_http(bad_pmids: str):
    """FastAPI TestClient against real endpoint (in-process, no network)."""
    from fastapi.testclient import TestClient

    saved = dict(os.environ)
    tmp = tempfile.mkdtemp(prefix="repro-pmid-")
    old_cwd = os.getcwd()
    try:
        os.chdir(tmp)
        os.environ["OPENAI_API_KEY"] = "test-placeholder-not-a-key"
        os.environ.setdefault("SSE_IDLE_TIMEOUT_SECONDS", "3")
        for mod in list(sys.modules):
            if mod == "main" or mod.startswith("main."):
                del sys.modules[mod]
        import main  # noqa: WPS433

        client = TestClient(main.app, raise_server_exceptions=False)
        fields = {
            "user_query": "What does fictional trial FAKE-DIET-001 say about fiber intake for adults?",
            "search_pubmed": "true",
            "search_pmid": "true",
            "pmids": bad_pmids,
            "search_pdf": "false",
            "benchmark_mode": "false",
            "agent_mode": "rule",
        }
        resp = client.post("/process_detailed_combined_query", data=fields)
        return {"status_code": resp.status_code, "body": resp.text[:500], "exception": None}
    except Exception as exc:
        return {
            "status_code": None,
            "body": "",
            "exception": f"{type(exc).__name__}: {exc}",
        }
    finally:
        os.chdir(old_cwd)
        os.environ.clear()
        os.environ.update(saved)


def main():
    spec = contract_expected()
    bad = spec["pmids"]
    print("=== repro_invalid_pmid.py ===")
    print(f"Source: {SOURCE_LINE}")
    print(f"Fictional bad pmids field: {bad!r}")
    print()
    print("CONTRACT EXPECTED:")
    print(f"  {spec['contract_expectation']}")
    print(f"  Jake fixture repo_behavior: {spec['repo_behavior']}")
    print()
    parsed = observe_parse(bad)
    print("OBSERVED (parse simulation):")
    print(f"  {parsed}")
    http = observe_http(bad)
    print("OBSERVED (TestClient POST):")
    print(f"  status_code={http['status_code']}")
    print(f"  body_snippet={http['body']!r}")
    if http["exception"]:
        print(f"  exception={http['exception']!r}")
    status = http["status_code"]
    client_ok = status is not None and 400 <= status < 500
    print()
    print(f"Client error (4xx) as contract expects: {client_ok}")
    return 0 if client_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
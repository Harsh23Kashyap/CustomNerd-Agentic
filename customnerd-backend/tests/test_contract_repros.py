"""Pytest wrapper for offline contract repro scripts."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

REPRO_DIR = Path(__file__).resolve().parent / "contract_fixtures" / "repros"


def _run(script: str) -> subprocess.CompletedProcess:
    path = REPRO_DIR / script
    return subprocess.run(
        [sys.executable, str(path)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def test_repro_error_stream_runs():
    proc = _run("repro_error_stream.py")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "stream_closed_after_terminal_error=True" in proc.stdout


def test_repro_invalid_pmid_documents_defect():
    proc = _run("repro_invalid_pmid.py")
    assert proc.returncode == 1
    assert "Client error (4xx) as contract expects: False" in (proc.stdout + proc.stderr)
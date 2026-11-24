# Contract fixture reproducers (offline)

Standalone scripts that exercise **real** wrapper code paths with fakes only. They print **OBSERVED** vs **CONTRACT EXPECTED** and cite source lines.

Fictional inputs match `dietnerd_example.json` / `cloudnerd_example.json` (same strings as Jake's fixtures).

| Script | Path exercised | Fixture reference |
|--------|----------------|-------------------|
| `repro_error_stream.py` | `main.event_generator` + `_TERMINAL_ERROR_KEY` terminal error | `sse_events.terminal_error_variant_contract` |
| `repro_invalid_pmid.py` | `process_detailed_combined_query` PMID parse (`main.py:540`) | `invalid_inputs.invalid_pmids_json` |

Run from repo root:

```powershell
$env:PYTHONUTF8=1
D:\Documents\proj\customnerd\.venv-contract\Scripts\python.exe customnerd-backend/tests/contract_fixtures/repros/repro_error_stream.py
D:\Documents\proj\customnerd\.venv-contract\Scripts\python.exe customnerd-backend/tests/contract_fixtures/repros/repro_invalid_pmid.py
```

No network, API keys, or LLM calls.
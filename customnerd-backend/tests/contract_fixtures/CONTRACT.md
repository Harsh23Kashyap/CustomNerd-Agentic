# Offline wrapper contract fixtures (DietNerd / CloudNerd)

Fictional request/response examples for comparing **Jake's** `Agentic-CustomNerd` branch with **this** `CustomNerd-Agentic` agentic wrapper (`daksh/agentic-wrapper`). Same fictional inputs and fake response shapes as Jake's fixtures; expected outputs reflect **this wrapper's** real behaviour. No live APIs, keys, or paid calls.

## Scope

| Area | Fixture files | Verified offline by |
|------|----------------|---------------------|
| POST form boundary | `dietnerd_example.json`, `cloudnerd_example.json` → `request.fields` | `test_contract_fixtures.py` (AST param names) |
| Session id | `session_response.body_shape` | Documented (UUID from handler) |
| SSE ordering | `sse_events.success_sequence` | `event_generator` extraction + replay |
| Terminal close rules | nonempty `end_output`, terminal `error`, ERROR progress only | `test_contract_fixtures.py` + `repros/repro_error_stream.py` |
| Config | `config` section | `resolve_agent_mode`, `AgentConfig`, `_normalize_retrieval_profile` |
| Saved state | `saved_state` | AST `files_to_copy`, reload loop, on-disk `saved_states/*` |
| Invalid PMID JSON | `invalid_inputs.invalid_pmids_json` | `repros/repro_invalid_pmid.py` + xfail test |

## Side-by-side: Jake repo vs this wrapper

### Request (`POST /process_detailed_combined_query`)

| Field | Jake branch | This wrapper |
|-------|-------------|--------------|
| `user_query` | Form (required string) | Form optional; empty → **400** `empty_question` (no session) |
| `search_pubmed` / `search_pmid` / `pmids` / `search_pdf` | Same | Same |
| `question_id` / `benchmark_mode` / `files` | Same | Same |
| `agent_mode` | **Not on endpoint** (contract-only in Jake fixture) | **Form field**: `off` \| `rule` \| `linear`; beats `AGENT_MODE` env |

### Session response

| | Jake | This wrapper |
|---|------|--------------|
| Success body | `{"session_id": "<uuid>"}` | Same |
| Empty question | Session created (legacy) or 422 | **400** without `session_id` |

### SSE streaming

| Event kind | Jake branch | This wrapper |
|------------|-------------|--------------|
| Progress | `{"update": <string or dict>}` | Same |
| Terminal answer | `{"update": {..., "end_output", "citations_obj"}}` closes when `end_output` nonempty | Same + optional **`agent`** object in rule/linear |
| Benchmark extras | Merged into terminal update | Same |
| Failure progress | `ERROR: ...` string only | `ERROR: ...` progress **then** `{"error": {type, message, stage, session_id}}` |
| Stream close | Answer with `end_output`; errors often **do not** close | Closes on terminal answer **or** terminal error object |
| Pre-connect updates | Lost (queue replaced) | **Preserved** (POST creates queue, SSE reuses it) |

### Config

| Checklist item | Jake branch | This wrapper |
|----------------|-------------|--------------|
| `off` / `rule` / `linear` | Not implemented; use retrieval `legacy`/`cascade`/`agentic` | **`agent_mode`** implemented (`agentic/config.py`) |
| Invalid agent mode | N/A | → `off` with warning |
| Retrieval profile | `agentic` mode for CloudNerd in profiles | **No `agentic` retrieval mode**; CloudNerd `cascade` + lexicon |
| `/eval/retrieval_profile` | `legacy` / `cascade` / `agentic` | `legacy` / `cascade` only |
| Controller limits | `agentic_config.py` (lead researcher) | `AgentConfig` defaults (`AGENT_MAX_*` env) |
| Default OpenAI chat model | `gpt-4o-mini` (typical) | `gpt-6.1-sol` via `OPENAI_CHAT_MODEL` |

### Saved state (`POST /load_state`)

| | Jake | This wrapper |
|---|------|--------------|
| `files_to_copy` list | 7 files (+ optional logo paths) | **Same list** |
| `variables.env` | Copy/merge | Copy + **merge preserving non-empty secrets** |
| `importlib.reload` | `openai_prompts`, `clean_query`, **`user_search_apis`** | `openai_prompts`, `clean_query` only |
| After load | Sets active nerd retrieval profile | Same |

## Adapter differences (bridge in client/adapter, not necessarily bugs)

1. **Dual meaning of "linear"** — Harsh checklist `linear` agent mode = this wrapper's `linear` pipeline. Jake's CloudNerd fixture tied `linear` to **retrieval** `agentic` + `run_lead_researcher`; map via adapter docs, not a single field.
2. **`search_pubmed` on CloudNerd** — Still the form flag name; UI/adapter may expose `stack_exchange_search_enabled`.
3. **CloudNerd retrieval profile** — Jake fixture: `mode: agentic`; this repo: `mode: cascade` with cloud **lexicon** (keyword routing).
4. **`/eval/retrieval_profile`** — Jake accepts `agentic`; this branch accepts `legacy` \| `cascade` only. Agentic orchestration is `agent_mode=rule|linear`, not retrieval profile mode.
5. **Terminal answer agent metadata** — This wrapper nests `agent` under the terminal `update` dict; checklist "agent info" may expect a different top-level name.
6. **Default LLM model id** — `gpt-6.1-sol` vs older `gpt-4-turbo` / `gpt-4o-mini` strings in comparative docs.
7. **`user_search_apis` reload** — Jake reloads the module after load_state; here only on-disk copy updates until process restart or manual reload (adapter may restart worker).

## Defects (this wrapper vs stated contract)

1. **Invalid PMID JSON on POST** — `json.loads(id_list)` at `main.py:540` has no try/except; malformed `pmids` yields **500**, not 4xx (`invalid_inputs` in fixtures).
2. **`user_search_apis` not reloaded after `/load_state`** — Copied file may not affect in-process imports until restart (differs from Jake and from full "hot reload" contract expectation).

## Expected failures (xfail)

| Test | What it demonstrates |
|------|----------------------|
| `test_invalid_pmids_post_returns_client_error` | Contract expects 4xx for bad `pmids` JSON; handler raises before background task. |

**Pass/xfail totals** are printed at the end of `python tests/test_contract_fixtures.py` and recorded in `wrapper-review-branch-report.txt` after CI-style runs.

## Environment / how to run

From repo root `CustomNerd-Agentic` with UTF-8 and the contract venv:

```powershell
$env:PYTHONUTF8=1

# Standalone unittest driver
python customnerd-backend/tests/test_contract_fixtures.py

# Pytest
D:\Documents\proj\customnerd\.venv-contract\Scripts\python.exe -m pytest customnerd-backend/tests/test_contract_fixtures.py customnerd-backend/tests/test_contract_repros.py -v -p no:cacheprovider

# Offline repro scripts (OBSERVED vs EXPECTED)
D:\Documents\proj\customnerd\.venv-contract\Scripts\python.exe customnerd-backend/tests/contract_fixtures/repros/repro_error_stream.py
D:\Documents\proj\customnerd\.venv-contract\Scripts\python.exe customnerd-backend/tests/contract_fixtures/repros/repro_invalid_pmid.py

# Existing wrapper suite (regression)
D:\Documents\proj\customnerd\.venv-contract\Scripts\python.exe -m pytest customnerd-backend/tests/agentic_wrapper -q -p no:cacheprovider
```

Dummy env only (`OPENAI_API_KEY=test-placeholder-not-a-key`, etc.). Do not commit `variables.env`.

## Nerd defaults (this branch)

| Nerd | Retrieval `mode` after load_state | Notable fields |
|------|-----------------------------------|----------------|
| DietNerd | `cascade` | `facet_suffix`: `[Humans]` |
| CloudNerd | `cascade` | `lexicon` (cloud keywords) |
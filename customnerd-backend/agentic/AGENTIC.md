# Agentic wrapper (Slice 0 + Slice 1)

`/process_detailed_combined_query` now picks a pipeline per request:

| mode | what runs |
|---|---|
| `off` (default) | `process_detailed_combined_logic`, unchanged |
| `rule` | `Controller` + `RulePolicy` wrapping the same backend functions |
| `linear` | `Controller` + `LinearPolicy`: the original step order, for parity tests |

Choose the mode with the `agent_mode` form field (per request) or `AGENT_MODE` in the env. An invalid value means `off`.

## Files
- `config.py`: `resolve_agent_mode`, `AgentConfig.from_env()` (limits, clamped).
- `controller.py`: `Budget`, `AgentState`, `LinearPolicy`, `RulePolicy`, `Controller`.
- `tools.py`: `BackendTools`, a thin adapter over the functions in `main.py` (lifecycle stages, progress updates, ERROR updates like the legacy flow).
- `organize.py`: fast Entrez → article mapping (no LLM).
- `errors.py`: error classification, key redaction, and the SSE error payload.

## Rule policy
validate → plan queries → retrieve → organize (fast Entrez; LLM only for records it can't map) → user docs → URL enrichment (only when the abstract is short) → relevance (budget-capped, highest keyword overlap first) → if 0 relevant and attempts < max: re-search with backup queries not yet tried → answer → citations.

## Stopping rules
- At most `AGENT_MAX_STEPS` steps, then the answer is forced.
- LLM-call cap, token cap and time cap. Gathering always keeps 2 calls for the answer.
- One re-search at most by default, and none if there are no new queries.
- A client disconnect is checked before every step.

## Errors
Any failure ends the stream with an `ERROR: …` update and then `{"error": {type, message, stage, session_id}}`, and the stream closes.

Types: `timeout`, `rate_limited`, `model_not_found`, `auth_error`, `connection_error`, `bad_request`, `upstream_error`, `missing_api_key`, `empty_answer`, `internal_error`.

## Result
The result has the usual fields plus `agent`: `{mode, stop_reason, steps, search_attempts, relevant_articles, retrieval_confidence, llm_calls, total_tokens, runtime_seconds, decisions[], limits}`.

## Tests
`python -m pytest tests/agentic_wrapper -q`:
- unit tests with fake tools
- end-to-end tests against an in-process uvicorn and a fake OpenAI server (no network, no key)

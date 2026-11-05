# Agentic wrapper (Slice 0 + Slice 1)

`/process_detailed_combined_query` now picks a pipeline per request:

| mode | what runs |
|---|---|
| `off` (default) | `process_detailed_combined_logic`, the original flow (same steps and prompts; it has the disconnect and empty-question guards described below) |
| `rule` | `Controller` + `RulePolicy` wrapping the same backend functions (the shipped wrapper) |
| `linear` | `Controller` + `LinearPolicy`: the original step order, for parity tests |

Choose the mode with the `agent_mode` form field (per request) or `AGENT_MODE` in the env. An invalid value means `off`.

## Changes even with `AGENT_MODE=off`
`off` runs the original steps and prompts, but this branch still changes how it behaves compared with `main`:

- **Default model.** Every OpenAI call that hardcoded `gpt-4-turbo` now uses `OPENAI_CHAT_MODEL`, default `gpt-6.1-sol` (`openai_executions.py`). `section_match`, which used `gpt-3.5-turbo-0125`, now uses `OPENAI_SMALL_CHAT_MODEL`, which defaults to the chat model. Set `OPENAI_CHAT_MODEL=gpt-4-turbo` and `OPENAI_SMALL_CHAT_MODEL=gpt-3.5-turbo-0125` to get the old models back.
- **Sampling params, timeout, retries.** With `OPENAI_SAMPLING_PARAMS=auto` (the default) a `temperature`/`top_p` a model rejects with a 400 is dropped and the call retried; on `main` the 400 surfaced. `OPENAI_TIMEOUT_SECONDS` / `OPENAI_MAX_RETRIES` set the client's timeout and SDK retries (unset: SDK defaults, as before).
- **Blank question: HTTP 400.** An empty, whitespace-only or missing `user_query` gets 400 `empty_question` before any session is created. On `main` (pinned FastAPI) an empty string ran the pipeline and a missing field was a 422.
- **The SSE stream reuses the POST's queue.** `event_generator` takes the queue `/process_detailed_combined_query` created instead of replacing it, so updates sent before the client connects (including an early error) are no longer lost.
- **The SSE stream closes after the answer.** It ends after the update carrying `end_output`, or after a terminal error event. On `main` it stayed open sending keep-alives until the client left.
- **Errors end the stream.** An exception in the original flow now sends `ERROR: <message>` and `{"error": {...}}` and closes the stream; on `main` the client was left waiting on keep-alives.
- **The request context is always set.** `run_detailed_combined_query` calls `set_request_context(session_id)` for every run, and the organize and relevance workers always get the session id (on `main`, only with `benchmark_mode=true`). Telemetry is still recorded only for benchmark runs (`record_llm_call` ignores a request id that `begin_request` didn't start); the disconnect guard is what reads it.
- **A client disconnect stops the run** (checkpoints before each stage plus the guard on every OpenAI call; see Client disconnect).
- **Frontend.** `index.js` shows the server's error message when the POST is rejected, instead of `HTTP error! status: 400`.

## Integration points (code outside `agentic/` that changed)
The wrapper is not purely additive. It hooks into the existing backend here:

- `main.py`: the `AGENT_MODE` / `agent_mode` gate (`run_detailed_combined_query`), disconnect tracking in the SSE generator, terminal SSE error events, the SSE stream reusing the queue the POST created, the empty-question check at the endpoint, and the original flow's disconnect guard.
- `openai_executions.py`: model, sampling, timeout and retry settings come from env (`OPENAI_CHAT_MODEL`, default `gpt-6.1-sol`; `OPENAI_SMALL_CHAT_MODEL`; `OPENAI_SAMPLING_PARAMS`; `OPENAI_TIMEOUT_SECONDS`; `OPENAI_MAX_RETRIES`), the drop-and-retry for rejected sampling params, and the per-call cancellation guard.
- `benchmarking/telemetry.py`: `get_request_usage` (read-only totals for the budget caps) and the request-cancellation registry (`RequestCancelled`).
- `requirements.txt`: versions pinned (see Dependencies).
- `variables.env`: documentation comments added, then untracked; the template is now `variables.env.example`.
- `customnerd-website/index.js`: shows the server's error message when the POST is rejected.

## Files
- `config.py`: `resolve_agent_mode`, `AgentConfig.from_env()` (limits, clamped).
- `controller.py`: `Budget`, `AgentState`, `LinearPolicy`, `RulePolicy`, `Controller`.
- `tools.py`: `BackendTools`, a thin adapter over the functions in `main.py` (lifecycle stages, progress updates, ERROR updates like the legacy flow).
- `organize.py`: fast Entrez → article mapping (no LLM).
- `errors.py`: error classification, key redaction, and the SSE error payload.

## Rule policy (what is measured)
validate → plan queries → retrieve → organize (fast Entrez; LLM only for records it can't map) → user docs → URL enrichment (only when the abstract is short) → relevance (budget-capped, highest keyword overlap first) → if 0 relevant and attempts < max: **one re-search** with backup queries not yet tried → answer → citations.

Benchmarks compare the wrapper exactly as it ships, so the measured policy is orchestration **plus** its retry behaviour, not only its stopping decisions:
- the single re-search when nothing relevant is found (`AGENT_MAX_SEARCH_ATTEMPTS=2`, i.e. at most one extra retrieval pass, skipped if there are no untried queries);
- the deterministic query fallback when query generation fails or returns nothing usable;
- one retry of the final answer when the model returns an empty answer;
- the OpenAI-layer retries both flows share (SDK retries per `OPENAI_MAX_RETRIES`, `_retryable_openai_call`, and the drop-and-retry for sampling params a model rejects).

## Stopping rules
- At most `AGENT_MAX_STEPS` steps, then the answer is forced.
- LLM-call cap, token cap and time cap. Gathering always keeps 2 calls for the answer.
- One re-search at most by default, and none if there are no new queries.
- A client disconnect is checked before every step, and by the model-call guard inside a step.

## Client disconnect (both flows)
Every session is watched from the moment the POST is accepted. If the SSE client goes away before the final answer or an error event, the session is marked cancelled (`benchmarking.telemetry.cancel_request`) and:
- every later OpenAI call made for that request raises `RequestCancelled` before it reaches the API (checked in `_chat_completions_create`, so queued calls in the organize/relevance thread pools never start, and `_retryable_openai_call` stops retrying);
- the controller stops before its next step (`rule` / `linear`); the original flow stops at checkpoints before each stage, which also covers non-LLM work such as retrieval and URL fetches;
- the run ends quietly (no error event, nobody is listening) and its telemetry is dropped.

Calls already in flight when the client leaves still finish (at most one per pool worker, 8 by default). The guard sits at the OpenAI choke point; other providers are stopped by the step/stage checkpoints only. In the original flow a disconnect during the organize step is acted on when its 20 s progress sleep ends (that sleep is unchanged).

`RequestCancelled` is a `BaseException` so the pipeline's broad `except Exception` handlers (which swallow per-article model errors) cannot absorb it.

## Empty questions (both flows)
An empty or whitespace-only `user_query` (or a missing one) is rejected at the endpoint with HTTP 400:

```json
{"error": {"type": "empty_question", "message": "Please enter a question so I can search the literature for you.", "stage": "validate", "session_id": null}}
```

No session, background task or model call is created. `user_query` is declared optional and checked in code, so this does not depend on how the installed FastAPI handles empty form fields. In `rule` / `linear` mode, punctuation-only and over-long questions still get the controller's polite rejection (also without a model call).

## Errors
Any failure ends the stream with an `ERROR: …` update and then `{"error": {type, message, stage, session_id}}`, and the stream closes.

Types: `timeout`, `rate_limited`, `model_not_found`, `auth_error`, `connection_error`, `bad_request`, `upstream_error`, `missing_api_key`, `empty_answer`, `internal_error`. The endpoint's own rejection uses `empty_question`.

## Result
The result has the usual fields plus `agent`: `{mode, stop_reason, steps, search_attempts, relevant_articles, retrieval_confidence, llm_calls, total_tokens, runtime_seconds, decisions[], limits}`.

## Environment file
`variables.env` is no longer tracked (it is gitignored). Copy `variables.env.example` to `variables.env` and fill in your keys, or let `setup.py` generate it. Pulling the untracking commit removes an unmodified tracked copy from an existing clone, so back up a local `variables.env` first.

The presets' `saved_states/<Nerd>/variables.env` files are untracked the same way (they are gitignored). Each preset has a `variables.env.example` listing the keys it uses, with empty values and `LLM="OpenAI"`; copy it to `variables.env` in the same folder and fill it in. Load State skips a preset's `variables.env` when it is missing, so without that copy it leaves the backend's `variables.env` as it is.

## Dependencies
Keep `requirements.txt` pinned; the tests run against those versions. With the newest FastAPI/Starlette (seen with FastAPI 0.162 / Starlette 1.10 / Pydantic 2.14) an empty required form field became a 422 before the endpoint ran. The endpoint now validates `user_query` itself, and the full suite passes on both the pinned stack and that newer one, but upgrade deliberately.

## Benchmarks
`benchmarking/smoke_agentic.py` runs one question in one mode against a running backend and writes a JSON summary (wall-clock seconds, LLM calls, tokens, cost, citations, answer, agent decisions) plus the raw SSE events:

```
cd customnerd-backend
python benchmarking/smoke_agentic.py http://127.0.0.1:8000 rule "<question>" out_rule.json
python benchmarking/smoke_agentic.py http://127.0.0.1:8000 off  "<question>" out_off.json
```

It makes real model and PubMed calls. A new run has the disconnect and empty-question fixes in both flows, and the comparison measures the wrapper's full policy (orchestration plus retries, including the single re-search).

**Pre-fix numbers.** The single-question numbers in the PR (folic acid and memory: original flow 262 s / 206 LLM calls / ~530k tokens, rule mode 81 s / 42 calls / ~42k tokens, both on 26 Oct with `gpt-6.1-sol`) were measured **before** the disconnect and empty-question fixes in this branch. Quote them as pre-fix until a fresh old-vs-new run on the current branch replaces them.

## Tests
`python -m pytest tests -q` (from `customnerd-backend/`):
- unit tests with fake tools (`test_controller.py`) and for cancellation and the OpenAI guard (`test_cancellation.py`)
- end-to-end tests against an in-process uvicorn and a fake OpenAI server (`test_e2e_sse.py`; no network, no key)

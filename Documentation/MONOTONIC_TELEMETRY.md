# Elapsed telemetry uses a monotonic clock

Request duration and lifecycle-scope duration were measured by subtracting wall-clock values. Clock corrections can make measured work appear to take zero seconds (a backward correction, clamped to zero) or far longer than elapsed time (a forward correction).

Use `time.monotonic()` only for the process-local start and elapsed subtraction. Keep wall-clock `started_at` metadata and completed-call timestamps unchanged. The monotonic origin is internal state only and is not serialized. Request rounding (milliseconds), lifecycle rounding (microseconds), nested-stage restoration, exception cleanup, token counts and cost policies stay unchanged.

This is a controlled clock-jump reproduction, not an observed production incident or a diagnosis of any earlier benchmark timeout. It does not measure provider latency, make a speed claim or align clocks across processes. Process-local request state is not a restart checkpoint. It does not change explicit caller-supplied values passed to `add_stage_runtime`, other duration timers, or the handling of missing/finalized request state.

## Branch

Fork-only stack on exact PR6 head `ccc499a3bc25c761b2d45e095bc0ae76b1831cc1`, targeting `fix/request-scoped-context-cleanup`. Earlier PR1-6 remain unmerged dependencies. No upstream, merge or deployment effect.

## Offline evidence

- 16 new regression cases: exact-base15fail/1pass; fixed16pass.
- Non-E2E wrapper suite232pass versusbase217pass/15newfailures.
- Root tests24pass.
- All73unique collected existing local fake-SSE nodes pass in completed22/22/22/7chunks (84.01s,28.43s,74.51s,3.77s), not a single-process full-suite run or live-model result.
- New cases control wall/monotonic clocks independently: backward/forward wall jumps, nested scopes on success/exception, restored caller stage, repeated rounded durations, unchanged call timestamps/tokens, unchanged wall start metadata and no private clock-origin field in the final report.

No live model/provider/scorer call, paid run, merge or deployment. Local SSE tests use controlled providers. Cost/rate/quality/billing conclusions are outside these timing checks.

## Review follow-up: legacy in-process state

If private request state lacks `started_monotonic`, finalize uses the single
finish-clock reading as its origin and returns runtime_seconds 0.0. This zero
is a compatibility placeholder, not a recovered elapsed measurement. Wall-clock
`started_at` is not subtracted from a monotonic clock. Existing calls, token/cost
records, lifecycle data and context cleanup remain intact. A present monotonic
origin retains the normal calculation.

Request state is process-local and is not restored across restarts; this test
does not establish that a live request survives deployment. Monotonic and older
wall-clock durations can differ slightly even without a clock correction. Do
not directly compare historical benchmark timings as if the measurement method
were unchanged. This change makes no speed or provider-latency claim.

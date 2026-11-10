# Completed calls with malformed token usage

Provider usage can arrive as a dictionary or an SDK object. An infinite token
count (numeric or a string such as `1e400`) raises OverflowError during integer
conversion. The outer telemetry handler suppresses that exception before it
appends the completed call. The controller then sees too few completed calls.

Treat that conversion failure the same way as existing invalid values: use zero
for that field and retain the existing text-token fallback. Always keep the
completed call in the running totals. Valid fields remain unchanged.

This is not precise billing. Invalid usage with no text may still count zero
tokens, missing model prices still report zero estimated cost, and caps remain
checked between steps rather than canceling in-flight work.

Offline checks on wrapper cc02a8d:
- 28 new cases: 24 fail/4 pass before; all 28 pass after. Dictionary and SDK
  object usage cover prompt/completion/total counts plus finite/null controls.
- Backend non-E2E selection: 124 pass/24 new failures before, 148 pass after.
- All 70 unique local fake-server E2E cases pass after, split into four runs.
  Three cases repeat, so there are 73 E2E executions. No real model/source calls.
- Existing root suite: 24 pass on the unchanged wrapper before this patch.

Use `python -m pytest tests/agentic_wrapper/test_usage_overflow.py -q` from
`customnerd-backend`. Full checks used an isolated local environment, pinned
FastAPI 0.115.10, Starlette 0.46.0 and Pydantic 2.7.0. Other dependencies are not
claimed identical to the maintainer's environment. External sockets were blocked;
loopback was permitted for fake servers. The tokenizer asset was cached before
blocking sockets. This is not the saved 20-question quality benchmark.

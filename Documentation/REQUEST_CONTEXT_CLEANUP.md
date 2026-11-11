# Targeted request-context cleanup

`clear_request_context(request_id)` previously ignored its argument and always cleared the active request ID and lifecycle stage in the current execution context. Finalizing request A while B is active therefore removed B's telemetry attribution and current-context cancellation lookup. Offline reproduction: begin A, begin B, finalize A, then record a B call without an explicit ID. The call was not recorded.

When an ID is supplied, clear only if it matches the current context ID. A different ID is a no-op for both context values. Argument-free cleanup remains unconditional, and matching cleanup still clears both values. Explicit-ID telemetry recording and explicit-ID cancellation lookups are unchanged.

This is a helper-boundary fix, not evidence of an observed production concurrency incident. ContextVars already isolate distinct async execution contexts; this fixes targeted cleanup within one context. It does not restore nested requests, change token totals/cost policy, repair missing provider accounting, cancel an in-flight provider call or add a spending cap. Existing absent-state finalization behavior remains unchanged.

Prepared as a fork-only stack on exact PR5 head `4f11c46cf15e55949586bc5bc44b06d7bf82a668`, target `feature/token-count-provenance`. Prior branches unchanged; no merge, deployment or upstream change.

Offline evidence:
- 16 new cases: baseline 12 failures/4 passes, fixed 16 passes. Covers request/stage attribution, cancellation guards, budget totals, matching/unconditional cleanup, explicit recording, copied contexts and lifecycle scopes.
- New plus controller selection passes 92 tests; non-E2E wrapper suite passes 216, versus baseline 204 passes/12 new failures. Root suite passes 24.
- Seven real local HTTP/fake-provider SSE cases pass: rule flow, pricing coverage payload, overflow retention payload, token provenance payload, controller disconnect, queued-call disconnect and LLM-call budget cap. Ten repeated unit selections pass 160 checks.
- Broader SSE batches did not finish within bounded execution attempts. Full SSE qualification is not claimed; timeout cause remains unverified. Relevant narrow payload cases pass separately.

External sockets blocked in qualification. No live model/provider calls, paid runs, real-account mutations or invoice/quality claims.

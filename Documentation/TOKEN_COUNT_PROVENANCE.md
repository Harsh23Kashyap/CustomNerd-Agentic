# Token-count provenance

Benchmark results now say where each saved token count came from. This is separate from static-price coverage. It does not prove the provider counted every token, a tokenizer is accurate for that model, all requests were recorded, or any invoice amount.

Each `llm_calls` entry adds `token_sources` with `input_tokens`, `output_tokens` and `total_tokens`:

- `provider_reported`: a supplied nonnegative value was normalized by the existing parser. Numeric strings and fractional values retain the existing integer conversion. This is not a new validity check.
- `text_estimate`: the existing prompt/completion-text fallback supplied that component.
- `component_derived`: the total came from component counts in the existing normalization/fallback pipeline. It is not a separately reported provider total.
- `unavailable`: the field had no usable value or fallback. Its existing numeric value remains zero where that was the prior behavior.

The result adds:

- `token_counts_provider_only`: true only when at least one call was recorded and every call has provider-reported input/output components, plus a provider-reported or component-derived total.
- `estimated_token_calls_count`: calls with at least one text-estimated field.
- `unavailable_token_calls_count`: calls with at least one unavailable field.

The two counts can overlap. A call with estimated input but no output count belongs to both. A request with no calls reports false/0/0, not complete accounting.

## Compatibility and limits

Token totals, aliases, costs, call counts and budget behavior are unchanged. The existing `cost_estimate_complete` still means static-rate coverage without a numeric cost overflow. It does not become a token-accuracy claim.

The existing numeric policy can produce a total before text fallback fills a missing component. For example, reported output=3 and absent input yield total=3 before a prompt-text input estimate is added. That total remains 3. `component_derived` identifies its origin but does not promise it equals the final saved input plus output. This change does not silently repair that separate budget/normalization policy.

Explicit reported zero components may still be replaced by text estimates when text is available, exactly as before. Provenance labels describe the values actually retained. Historical saved artifacts are not rewritten and cannot gain provenance retroactively.

No prompts, completions, credentials or raw usage payloads are added to the result.

## Offline verification

Base: PR4 head `82a0bc7ec60a7ce7996e692c300473fc46ce009b`, itself stacked on unmerged PR3/PR2/PR1.

- 21 new unit cases and one real local SSE payload case: baseline 22 failures; changed 22 passes across the focused runs.
- Non-E2E wrapper suite: 200 passes. Root suite: 24 passes.
- Entire 73-case fake-server SSE suite: 22 + 23 + 7 + 21 passes in separate processes. These are local fixtures, not provider/model quality runs.
- 4,000 comparisons against the original `_normalize_usage` function preserve numeric normalization for dict/object usage, aliases, missing values, fractional strings, negatives, invalid/nonfinite values and huge integers.
- External sockets blocked; loopback allowed for the local fake-server tests. No provider/model/scorer or paid run, merge or deployment.

# Pricing coverage in benchmark telemetry

`estimated_cost_usd` and its legacy `llm_cost_usd_estimate` alias remain numeric
for compatibility. They sum only the rates available in the existing static
pricing table. An unconfigured model still contributes zero to that legacy
sum, but zero must not be read as free usage.

Benchmark results now include:

- `unpriced_llm_calls_count`: recorded calls without a matching configured rate.
- `cost_estimate_complete`: true only when there is at least one recorded call
  and every recorded call has a matching configured rate.
- Each `llm_calls` entry has `pricing_known`, meaning a rate was found in that
  static table, including an explicit zero rate for a local provider.

These fields describe table coverage, not current rates, billing completeness,
provider invoices, missing telemetry, in-flight calls or answer quality. A true
flag does not prove the configured table is up to date. No rates were added or
updated in this change. Prefix matching follows the existing resolver. Unknown
request IDs and requests without calls return a false completeness flag.

Budget behavior, token counts, numeric cost aliases and off-mode behavior are
unchanged. Consumers should show an incomplete-estimate warning when the flag
is false, rather than claim that a zero estimate establishes zero cost.

## Numeric overflow follow-up

Completed calls whose token counts cannot fit floating-point cost arithmetic
are still recorded with their exact normalized integer tokens. Their call cost
contributes zero to the legacy numeric subtotal, with
`cost_estimate_error: "numeric_overflow"`. The request's
`uncosted_llm_calls_count` counts these cases and `cost_estimate_complete` is
false. `unpriced_llm_calls_count` still means missing table entries only;
`pricing_known` can be true while a call's estimate overflows. A valid numeric
subtotal from earlier calls is preserved. No overflow value is emitted as an
infinite JSON number. This does not correct inaccurate provider usage or prove
that telemetry captured every call.

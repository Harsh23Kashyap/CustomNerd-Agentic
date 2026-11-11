
## Review follow-up: SSE assertion

The pricing-coverage E2E assertion now checks both `pricing_known` and the
absence of `cost_estimate_error`, matching finalize logic. It is shared with the
existing SSE overflow test. Twelve controlled call-list cases check agreement
with the real finalizer and rejection of an inverted completeness flag. The
old E2E expectation disagrees with the actual policy on four of these fixtures.
This is a test correction only: runtime cost policy and arithmetic are unchanged.

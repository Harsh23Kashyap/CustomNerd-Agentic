"""Shared assertion for benchmark payload pricing coverage, not a billing check."""


def assert_cost_coverage(final):
    calls = final['llm_calls']
    assert final['unpriced_llm_calls_count'] == sum(
        not call['pricing_known'] for call in calls
    )
    assert final['cost_estimate_complete'] == (
        bool(calls) and all(
            call['pricing_known'] and not call.get('cost_estimate_error')
            for call in calls
        )
    )

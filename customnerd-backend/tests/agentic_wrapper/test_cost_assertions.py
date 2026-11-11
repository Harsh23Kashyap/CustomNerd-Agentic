"""Regression coverage of the shared E2E cost-coverage assertion."""
import pytest
from benchmarking import telemetry as t
from tests.agentic_wrapper.cost_assertions import assert_cost_coverage

CASES = [
    ([], False),
    ([(True, None)], True),
    ([(True, '')], True),
    ([(True, 'numeric_overflow')], False),
    ([(False, None)], False),
    ([(False, 'numeric_overflow')], False),
    ([(True, None), (True, None)], True),
    ([(True, None), (True, 'numeric_overflow')], False),
    ([(True, 'numeric_overflow'), (True, None)], False),
    ([(True, None), (False, None)], False),
    ([(False, None), (True, 'numeric_overflow')], False),
    ([(True, None), (True, None), (True, 'numeric_overflow')], False),
]

@pytest.mark.parametrize('coverage,complete', CASES)
def test_shared_assertion_agrees_with_actual_finalize(coverage, complete):
    rid='assertion-regression'
    t.begin_request(rid)
    try:
        for i, (known, error) in enumerate(coverage):
            call={'pricing_known':known,'token_sources':{'input_tokens':'provider_reported','output_tokens':'provider_reported','total_tokens':'component_derived'}}
            if error is not None: call['cost_estimate_error']=error
            t._REQUESTS[rid]['llm_calls'].append(call)
        final=t.finalize_request(rid)
        assert final['cost_estimate_complete'] is complete
        assert_cost_coverage(final)
        wrong=dict(final, cost_estimate_complete=not complete)
        with pytest.raises(AssertionError): assert_cost_coverage(wrong)
    finally:
        t._REQUESTS.pop(rid,None)
        t.clear_request_context()

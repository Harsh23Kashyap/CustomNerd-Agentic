"""Malformed provider usage must not erase completed calls from the budget."""
import uuid
from types import SimpleNamespace

import pytest

from agentic.config import AgentConfig
from agentic.controller import Budget
from benchmarking import telemetry


@pytest.mark.parametrize('object_usage', [False, True])
@pytest.mark.parametrize('field', ['prompt_tokens', 'completion_tokens', 'total_tokens'])
@pytest.mark.parametrize('raw', [float('inf'), float('-inf'), 'Infinity', '1e400'])
def test_overflowing_usage_still_counts_completed_call(field, raw, object_usage):
    rid = f'usage-overflow-{uuid.uuid4()}'
    telemetry.begin_request(rid)
    try:
        usage = {'prompt_tokens': 5, 'completion_tokens': 3, 'total_tokens': 8}
        usage[field] = raw
        if object_usage:
            usage = SimpleNamespace(**usage)
        telemetry.record_llm_call(
            provider='openai', model='fixture-unpriced', usage=usage,
            prompt_text='A fixture question', completion_text='A fixture answer', request_id=rid,
        )
        recorded = telemetry.get_request_usage(rid)
        assert recorded['llm_calls'] == 1
        assert recorded['total_tokens'] > 0
        budget = Budget(AgentConfig(max_llm_calls=3), lambda: telemetry.get_request_usage(rid))
        assert budget.exhausted() == 'llm_call_cap'
        report = telemetry.finalize_request(rid)
        assert len(report['llm_calls']) == 1
        assert report['llm_calls'][0]['model'] == 'fixture-unpriced'
    finally:
        telemetry.finalize_request(rid)


@pytest.mark.parametrize('usage', [
    {'prompt_tokens': 5, 'completion_tokens': 3, 'total_tokens': 8},
    {'input_tokens': '5', 'output_tokens': '3', 'total_tokens': '8'},
    {'prompt_tokens': float('nan'), 'completion_tokens': 3},
    None,
])
def test_existing_usage_shapes_keep_call_count(usage):
    rid = f'usage-control-{uuid.uuid4()}'
    telemetry.begin_request(rid)
    try:
        telemetry.record_llm_call(
            provider='openai', model='fixture-unpriced', usage=usage,
            prompt_text='A fixture question', completion_text='A fixture answer', request_id=rid,
        )
        assert telemetry.get_request_usage(rid)['llm_calls'] == 1
        assert len(telemetry.finalize_request(rid)['llm_calls']) == 1
    finally:
        telemetry.finalize_request(rid)

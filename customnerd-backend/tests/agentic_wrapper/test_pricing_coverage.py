"""Pricing coverage is metadata, never proof of a provider bill."""
import uuid
import pytest
from benchmarking import telemetry

@pytest.mark.parametrize('provider,model,known', [
    ('openai','fixture-unpriced',False),('unknown','fixture-model',False),
    ('openai','',False),('','fixture-model',False),
    ('openai','gpt-4o-mini',True),('openai','gpt-4o-mini-2024-07-18',True),
    ('anthropic','claude-sonnet-4-5-20250929',True),
    ('gemini','gemini-2.5-flash',True),('ollama','local-fixture',True),
])
def test_call_and_request_pricing_coverage(provider,model,known):
    rid=str(uuid.uuid4());telemetry.begin_request(rid)
    try:
        telemetry.record_llm_call(provider=provider,model=model,usage={'prompt_tokens':100,'completion_tokens':20},request_id=rid)
        report=telemetry.finalize_request(rid)
        assert report['cost_estimate_complete'] is known
        assert report['unpriced_llm_calls_count']==(0 if known else 1)
        assert report['llm_calls'][0]['pricing_known'] is known
        assert report['total_tokens']==120
        assert len(report['llm_calls'])==1
        if not known:
            assert report['estimated_cost_usd']==0
        if model=='gpt-4o-mini':
            assert report['estimated_cost_usd']==pytest.approx(0.000027)
        assert telemetry.get_request_usage(rid) is None
    finally:telemetry.finalize_request(rid)

@pytest.mark.parametrize('first_known',[True,False])
def test_mixed_request_remains_incomplete(first_known):
    rid=str(uuid.uuid4());telemetry.begin_request(rid)
    models=['gpt-4o-mini','fixture-unpriced'];models=models if first_known else models[::-1]
    try:
        for model in models:
            telemetry.record_llm_call(provider='openai',model=model,usage={'input_tokens':100,'output_tokens':20},request_id=rid)
        report=telemetry.finalize_request(rid)
        assert report['cost_estimate_complete'] is False
        assert report['unpriced_llm_calls_count']==1
        assert report['estimated_cost_usd']>0
        assert len(report['llm_calls'])==2
    finally:telemetry.finalize_request(rid)

def test_zero_priced_local_call_is_not_missing_price():
    rid=str(uuid.uuid4());telemetry.begin_request(rid)
    telemetry.record_llm_call(provider='ollama',model='fixture-local',request_id=rid)
    report=telemetry.finalize_request(rid)
    assert report['estimated_cost_usd']==0
    assert report['cost_estimate_complete'] is True
    assert report['unpriced_llm_calls_count']==0

@pytest.mark.parametrize('tracked',[True,False])
def test_no_calls_does_not_assert_complete_estimate(tracked):
    rid=str(uuid.uuid4())
    if tracked:telemetry.begin_request(rid)
    report=telemetry.finalize_request(rid)
    assert report['cost_estimate_complete'] is False
    assert report['unpriced_llm_calls_count']==0
    assert report['llm_calls']==[]

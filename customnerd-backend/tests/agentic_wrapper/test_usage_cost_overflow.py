"""Finite integer usage must not disappear when USD float arithmetic overflows."""
import math
import uuid
from types import SimpleNamespace
import pytest
from benchmarking import telemetry

@pytest.mark.parametrize('object_usage',[False,True])
@pytest.mark.parametrize('field',['prompt_tokens','completion_tokens','total_tokens'])
@pytest.mark.parametrize('raw',[10**1000,'1'+'0'*1000])
def test_huge_integer_usage_still_records_completed_call(object_usage,field,raw):
    rid=str(uuid.uuid4());telemetry.begin_request(rid)
    usage={'prompt_tokens':5,'completion_tokens':3,'total_tokens':8};usage[field]=raw
    if object_usage:usage=SimpleNamespace(**usage)
    try:
        telemetry.record_llm_call(provider='openai',model='gpt-4o-mini',usage=usage,request_id=rid)
        running=telemetry.get_request_usage(rid)
        assert running['llm_calls']==1
        report=telemetry.finalize_request(rid)
        call=report['llm_calls'][0]
        normalized={'prompt_tokens':'input_tokens','completion_tokens':'output_tokens','total_tokens':'total_tokens'}[field]
        assert call[normalized]==int(raw)
        assert math.isfinite(report['estimated_cost_usd'])
        if field!='total_tokens':
            assert call['cost_estimate_error']=='numeric_overflow'
            assert report['cost_estimate_complete'] is False
            assert report['uncosted_llm_calls_count']==1
            assert report['unpriced_llm_calls_count']==0
        else:
            assert call['cost_estimate_error'] is None
            assert report['cost_estimate_complete'] is True
    finally:telemetry.finalize_request(rid)

@pytest.mark.parametrize('model',['fixture-unpriced','gpt-4o-mini'])
def test_huge_cost_does_not_erase_a_previous_call(model):
    rid=str(uuid.uuid4());telemetry.begin_request(rid)
    try:
        for usage in ({'input_tokens':5,'output_tokens':3},{'input_tokens':10**1000,'output_tokens':3}):
            telemetry.record_llm_call(provider='openai',model=model,usage=usage,request_id=rid)
        assert telemetry.get_request_usage(rid)['llm_calls']==2
        report=telemetry.finalize_request(rid)
        assert len(report['llm_calls'])==2
        assert math.isfinite(report['estimated_cost_usd'])
        assert report['unpriced_llm_calls_count']==(2 if model=='fixture-unpriced' else 0)
        assert report['uncosted_llm_calls_count']==1
        assert report['cost_estimate_complete'] is False
    finally:telemetry.finalize_request(rid)


def test_cost_subtotal_overflow_keeps_both_calls_and_finite_subtotal(monkeypatch):
    monkeypatch.setattr(telemetry,'_resolve_rates',lambda *_:{'input':1e308,'output':0})
    rid=str(uuid.uuid4());telemetry.begin_request(rid)
    try:
        for _ in range(2):
            telemetry.record_llm_call(provider='fixture',model='fixture',usage={'input_tokens':1000},request_id=rid)
        report=telemetry.finalize_request(rid)
        assert len(report['llm_calls'])==2
        assert report['estimated_cost_usd']==1e308
        assert report['llm_calls'][0]['cost_estimate_error'] is None
        assert report['llm_calls'][1]['cost_estimate_error']=='numeric_overflow'
        assert report['uncosted_llm_calls_count']==1
        assert report['cost_estimate_complete'] is False
    finally:telemetry.finalize_request(rid)


def test_zero_tokens_and_normal_rate_keep_legacy_cost(monkeypatch):
    rid=str(uuid.uuid4());telemetry.begin_request(rid)
    telemetry.record_llm_call(provider='openai',model='gpt-4o-mini',usage={'input_tokens':0,'output_tokens':0},request_id=rid)
    report=telemetry.finalize_request(rid)
    assert report['estimated_cost_usd']==0
    assert report['uncosted_llm_calls_count']==0
    assert report['cost_estimate_complete'] is True


def test_overflow_report_serializes_without_nan_or_infinity():
    import json
    rid=str(uuid.uuid4());telemetry.begin_request(rid)
    telemetry.record_llm_call(provider='openai',model='gpt-4o-mini',usage={'input_tokens':10**1000},request_id=rid)
    report=telemetry.finalize_request(rid)
    text=json.dumps(report,allow_nan=False)
    assert 'numeric_overflow' in text
    assert len(report['llm_calls'])==1

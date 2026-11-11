"""Token provenance is metadata, not proof of provider accounting or billing."""
from types import SimpleNamespace
import uuid
import pytest
from benchmarking import telemetry


def record(usage=None, **kwargs):
    rid = str(uuid.uuid4())
    telemetry.begin_request(rid)
    telemetry.record_llm_call(provider='openai', model='gpt-4o-mini', usage=usage, request_id=rid, **kwargs)
    report = telemetry.finalize_request(rid)
    assert len(report['llm_calls']) == 1
    return report, report['llm_calls'][0]


@pytest.mark.parametrize('object_usage', [False, True])
@pytest.mark.parametrize('keys', [
    ('prompt_tokens','completion_tokens','total_tokens'),
    ('input_tokens','output_tokens','total_tokens'),
    ('prompt_token_count','candidates_token_count','total_token_count'),
])
def test_provider_aliases_keep_numeric_totals_and_sources(object_usage, keys):
    usage = dict(zip(keys, (100,20,120)))
    report, call = record(SimpleNamespace(**usage) if object_usage else usage)
    assert call['token_sources'] == dict.fromkeys(('input_tokens','output_tokens','total_tokens'), 'provider_reported')
    assert report['token_counts_provider_only'] is True
    assert report['estimated_token_calls_count'] == 0
    assert report['unavailable_token_calls_count'] == 0
    assert (report['input_tokens'],report['output_tokens'],report['total_tokens']) == (100,20,120)
    assert report['estimated_cost_usd'] == pytest.approx(.000027)


@pytest.mark.parametrize('usage', [None, {}, {'prompt_tokens': float('inf')}, {'prompt_tokens': 'invalid'}])
def test_missing_or_invalid_usage_without_text_is_unavailable(usage):
    report, call = record(usage)
    assert call['token_sources'] == dict.fromkeys(('input_tokens','output_tokens','total_tokens'), 'unavailable')
    assert report['token_counts_provider_only'] is False
    assert report['estimated_token_calls_count'] == 0
    assert report['unavailable_token_calls_count'] == 1
    assert report['total_tokens'] == 0
    # Keep the prior static-rate coverage meaning separate from token sources.
    assert report['cost_estimate_complete'] is True


@pytest.mark.parametrize('usage', [None, {}, {'prompt_tokens': 0, 'completion_tokens': 0}])
def test_text_fallback_identifies_fields_without_changing_numbers(usage):
    report, call = record(usage, prompt_text='hello world', completion_text='done')
    assert call['token_sources'] == {'input_tokens':'text_estimate','output_tokens':'text_estimate','total_tokens':'component_derived'}
    assert report['estimated_token_calls_count'] == 1
    assert report['unavailable_token_calls_count'] == 0
    assert report['token_counts_provider_only'] is False
    assert report['total_tokens'] == report['input_tokens'] + report['output_tokens']
    assert report['input_tokens'] == telemetry._estimate_tokens('hello world')


def test_partial_text_fallback_marks_remaining_unknown_component():
    report, call = record(None, prompt_text='hello world')
    assert call['token_sources'] == {'input_tokens':'text_estimate','output_tokens':'unavailable','total_tokens':'component_derived'}
    assert report['estimated_token_calls_count'] == 1
    assert report['unavailable_token_calls_count'] == 1


def test_total_only_usage_does_not_claim_components_are_reported():
    report, call = record({'total_tokens':120})
    assert call['token_sources'] == {'input_tokens':'unavailable','output_tokens':'unavailable','total_tokens':'provider_reported'}
    assert report['token_counts_provider_only'] is False
    assert report['total_tokens'] == 120


def test_total_derived_from_reported_components_is_provider_only():
    report, call = record({'input_tokens':100,'output_tokens':20})
    assert call['token_sources']['total_tokens'] == 'component_derived'
    assert report['token_counts_provider_only'] is True


def test_reported_zero_components_without_text_are_not_unavailable():
    report, call = record({'input_tokens':0,'output_tokens':0})
    assert call['token_sources'] == {'input_tokens':'provider_reported','output_tokens':'provider_reported','total_tokens':'component_derived'}
    assert report['token_counts_provider_only'] is True
    assert report['total_tokens'] == 0


@pytest.mark.parametrize('tracked', [False, True])
def test_no_calls_never_claims_provider_only_counts(tracked):
    rid = str(uuid.uuid4())
    if tracked:
        telemetry.begin_request(rid)
    report = telemetry.finalize_request(rid)
    assert report['token_counts_provider_only'] is False
    assert report['estimated_token_calls_count'] == 0
    assert report['unavailable_token_calls_count'] == 0


def test_mixed_request_retains_call_sources_and_coverage_counts():
    rid = str(uuid.uuid4())
    telemetry.begin_request(rid)
    for usage, prompt in [({'input_tokens':1,'output_tokens':2},None),(None,'hello'),(None,None)]:
        telemetry.record_llm_call(provider='openai',model='gpt-4o-mini',usage=usage,prompt_text=prompt,request_id=rid)
    report = telemetry.finalize_request(rid)
    assert len(report['llm_calls']) == 3
    assert report['estimated_token_calls_count'] == 1
    assert report['unavailable_token_calls_count'] == 2
    assert report['token_counts_provider_only'] is False
    assert telemetry.get_request_usage(rid) is None


def test_partial_legacy_total_is_not_silently_repaired():
    report, call = record({'output_tokens':3}, prompt_text='hello world')
    assert call['token_sources'] == {'input_tokens':'text_estimate','output_tokens':'provider_reported','total_tokens':'component_derived'}
    # Legacy total is derived before missing-input text fallback. Metadata
    # must not quietly change budgets or repair this separate numeric policy.
    assert report['total_tokens'] == 3
    assert report['input_tokens'] == telemetry._estimate_tokens('hello world')
    assert report['token_counts_provider_only'] is False

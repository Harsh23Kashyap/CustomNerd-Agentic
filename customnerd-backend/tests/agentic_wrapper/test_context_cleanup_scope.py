"""Targeted cleanup must not erase a different active request's context."""
from contextvars import copy_context
import uuid
import pytest
from benchmarking import telemetry as t
from agentic.controller import Budget,AgentConfig

@pytest.fixture
def ids():
    a,b=[str(uuid.uuid4()) for _ in range(2)]
    t.begin_request(a);t.begin_request(b);t.set_lifecycle_stage('Final Answer')
    yield a,b
    t.finalize_request(a);t.finalize_request(b);t.clear_request_context()
    t.release_request_cancellation(a);t.release_request_cancellation(b)

def record():t.record_llm_call(provider='ollama',model='offline',usage={'input_tokens':1,'output_tokens':2})

def test_unrelated_cleanup_preserves_active_id(ids):
    a,b=ids;t.clear_request_context(a)
    assert t._resolve_request_id(None)==b

def test_unrelated_cleanup_preserves_stage(ids):
    a,b=ids;t.clear_request_context(a)
    assert t._LIFECYCLE_STAGE_CTX.get()=='Final Answer'

def test_unrelated_cleanup_keeps_completed_call_attribution(ids):
    a,b=ids;t.clear_request_context(a);record()
    assert t.get_request_usage(b)['llm_calls']==1
    assert t.get_request_usage(a)['llm_calls']==0

def test_unrelated_finalization_preserves_current_id(ids):
    a,b=ids;t.finalize_request(a)
    assert t._resolve_request_id(None)==b

def test_unrelated_finalization_preserves_lifecycle_attribution(ids):
    a,b=ids;t.finalize_request(a);record()
    report=t.finalize_request(b)
    assert len(report['llm_calls'])==1
    assert report['llm_calls'][0]['lifecycle_stage']=='Final Answer'

def test_repeated_unrelated_cleanup_is_safe(ids):
    a,b=ids
    for _ in range(4):t.clear_request_context(a)
    record();assert t.get_request_usage(b)['total_tokens']==3

def test_unknown_id_cleanup_preserves_active_request(ids):
    a,b=ids;t.clear_request_context('unknown-offline');record()
    assert t.get_request_usage(b)['llm_calls']==1

def test_current_cancel_lookup_survives_unrelated_cleanup(ids):
    a,b=ids;t.watch_request_cancellation(b);t.cancel_request(b)
    t.clear_request_context(a)
    assert t.is_request_cancelled()

def test_cancel_guard_still_raises_after_unrelated_cleanup(ids):
    a,b=ids;t.watch_request_cancellation(b);t.cancel_request(b)
    t.clear_request_context(a)
    with pytest.raises(t.RequestCancelled):t.raise_if_request_cancelled()

def test_unrelated_cleanup_does_not_reset_budget_counts(ids):
    a,b=ids;t.clear_request_context(a);record()
    budget=Budget(AgentConfig(max_total_tokens=3),lambda:t.get_request_usage(b))
    assert budget.exhausted()=='token_cap'

def test_matching_cleanup_still_clears_both_context_values(ids):
    a,b=ids;t.clear_request_context(b)
    assert t._resolve_request_id(None) is None
    assert t._LIFECYCLE_STAGE_CTX.get() is None

def test_argument_free_cleanup_remains_unconditional(ids):
    t.clear_request_context()
    assert t._resolve_request_id(None) is None
    assert t._LIFECYCLE_STAGE_CTX.get() is None

def test_explicit_record_remains_possible_without_context(ids):
    a,b=ids;t.clear_request_context(b)
    t.record_llm_call(provider='ollama',model='offline',usage={'input_tokens':1},request_id=b)
    assert t.get_request_usage(b)['llm_calls']==1

def test_copied_context_cleanup_does_not_change_parent(ids):
    a,b=ids
    child=copy_context()
    child.run(t.clear_request_context,b)
    assert t._resolve_request_id(None)==b
    assert child.run(t._resolve_request_id,None) is None

@pytest.mark.parametrize('stage',['Retrieval','Reranking'])
def test_active_scope_restores_stage_after_unrelated_cleanup(ids,stage):
    a,b=ids
    with t.lifecycle_scope(stage):
        t.clear_request_context(a);record()
    report=t.finalize_request(b)
    assert report['llm_calls'][0]['lifecycle_stage']==stage
    assert report['lifecycle'][stage]['llm_calls_count']==1

"""Legacy-state compatibility is not request persistence or recovered timing."""
import pytest
from benchmarking import telemetry as t

@pytest.mark.parametrize('wall', [-100000.,0.,1000.,1e10])
@pytest.mark.parametrize('finish', [0.,50.125,1e8])
def test_legacy_origin_missing_keeps_results_and_cleans_context(monkeypatch,wall,finish):
    rid='legacy-timing-regression'
    monkeypatch.setattr(t.time,'time',lambda: wall)
    clock=[]
    def mono():clock.append(finish);return finish
    monkeypatch.setattr(t.time,'monotonic',mono)
    t.begin_request(rid)
    t.record_llm_call(provider='ollama',model='offline',usage={'input_tokens':2,'output_tokens':3})
    t.add_stage_runtime('Final Answer',1.25)
    del t._REQUESTS[rid]['started_monotonic']
    clock.clear()
    try:
        result=t.finalize_request(rid)
        assert result['runtime_seconds']==0.0
        assert clock==[finish]
        assert result['input_tokens']==2 and result['output_tokens']==3
        assert result['total_tokens']==5 and len(result['llm_calls'])==1
        assert result['llm_calls'][0]['timestamp']==wall
        assert result['lifecycle']['Final Answer']['runtime_seconds']==1.25
        assert rid not in t._REQUESTS and t._REQUEST_ID_CTX.get() is None
        assert 'started_at' not in result and 'started_monotonic' not in result
        assert t.finalize_request(rid)['runtime_seconds']==0.0
    finally:
        t._REQUESTS.pop(rid,None);t.clear_request_context()

@pytest.mark.parametrize('elapsed',[0.,.125,5.,100.])
def test_present_origin_not_replaced_with_finish(monkeypatch,elapsed):
    rid='known-timing-regression'
    mono={'value':100.}
    monkeypatch.setattr(t.time,'monotonic',lambda:mono['value'])
    t.begin_request(rid);mono['value']+=elapsed
    try:assert t.finalize_request(rid)['runtime_seconds']==elapsed
    finally:t._REQUESTS.pop(rid,None);t.clear_request_context()

"""Elapsed measurements follow a monotonic clock, timestamps remain wall time."""
import pytest
from benchmarking import telemetry as t

@pytest.fixture(autouse=True)
def cleanup():
 yield
 for rid in ['clock-test','other-test']:t.finalize_request(rid)
 t.clear_request_context()

def clocks(monkeypatch):
 state={'wall':1000.,'mono':50.}
 monkeypatch.setattr(t.time,'time',lambda:state['wall'])
 monkeypatch.setattr(t.time,'monotonic',lambda:state['mono'])
 return state

@pytest.mark.parametrize('jump',[-10000.,-100.,0.,3600.])
def test_request_elapsed_ignores_wall_clock_jump(monkeypatch,jump):
 c=clocks(monkeypatch);t.begin_request('clock-test')
 c.update(wall=1000.+jump,mono=52.125)
 r=t.finalize_request('clock-test')
 assert r['runtime_seconds']==2.125

@pytest.mark.parametrize('jump',[-10000.,-100.,0.,3600.])
def test_stage_elapsed_ignores_wall_clock_jump(monkeypatch,jump):
 c=clocks(monkeypatch);t.begin_request('clock-test')
 with t.lifecycle_scope('Final Answer'):
  c.update(wall=1000.+jump,mono=51.25)
 r=t.finalize_request('clock-test')
 assert r['lifecycle']['Final Answer']['runtime_seconds']==1.25

@pytest.mark.parametrize('exception',[False,True])
def test_stage_exception_and_nested_scope_restore(monkeypatch,exception):
 c=clocks(monkeypatch);t.begin_request('clock-test');t.set_lifecycle_stage('Caller')
 try:
  with t.lifecycle_scope('Outer'):
   c['mono']=51.
   with t.lifecycle_scope('Inner'):
    c.update(wall=-999.,mono=52.)
    if exception:raise ValueError('offline timing fixture')
   c['mono']=53.
 except ValueError:pass
 assert t._LIFECYCLE_STAGE_CTX.get()=='Caller'
 r=t.finalize_request('clock-test')
 assert r['lifecycle']['Inner']['runtime_seconds']==1.
 assert r['lifecycle']['Outer']['runtime_seconds']==(2. if exception else 3.)

@pytest.mark.parametrize('elapsed',[.1234567,2.0000004])
def test_repeated_stage_durations_accumulate_with_existing_rounding(monkeypatch,elapsed):
 c=clocks(monkeypatch);t.begin_request('clock-test')
 for i in range(2):
  with t.lifecycle_scope('Repeated'):
   c['mono']+=elapsed;c['wall']-=200.
 r=t.finalize_request('clock-test')
 assert r['lifecycle']['Repeated']['runtime_seconds']==round(round(elapsed,6)*2,6)

@pytest.mark.parametrize('wall',[999.,-100.,999999.])
def test_call_timestamp_and_token_accounting_stay_wall_based(monkeypatch,wall):
 c=clocks(monkeypatch);t.begin_request('clock-test');c.update(wall=wall,mono=51.)
 t.record_llm_call(provider='ollama',model='offline',usage={'input_tokens':2,'output_tokens':3})
 r=t.finalize_request('clock-test')
 assert r['llm_calls'][0]['timestamp']==wall
 assert r['input_tokens']==2 and r['output_tokens']==3 and r['total_tokens']==5
 assert r['runtime_seconds']==1.


def test_private_start_metadata_keeps_wall_time(monkeypatch):
 clocks(monkeypatch);t.begin_request('clock-test')
 assert t._REQUESTS['clock-test']['started_at']==1000.
 r=t.finalize_request('clock-test')
 assert 'started_at' not in r and 'started_monotonic' not in r

"""Real HTTP/SSE completion with a loopback fake model and bad stage timings."""
import json
import math
import pytest
from tests.agentic_wrapper.test_e2e_sse import app_server, env, ask


@pytest.mark.parametrize('value', [float('inf'), float('-inf'), float('nan'),
                                  'bad', None, [], {}, 10 ** 1000, -1, '2.5'])
def test_sse_completion_survives_bad_runtime(env, monkeypatch, value):
    from benchmarking import telemetry
    original = telemetry.add_stage_runtime

    def add_runtime(stage, runtime_seconds, *, request_id=None):
        original(stage, value, request_id=request_id)
        original(stage, runtime_seconds, request_id=request_id)

    monkeypatch.setattr(telemetry, 'add_stage_runtime', add_runtime)
    result = ask(env['base'], 'Does folic acid improve memory?', agent_mode='rule')
    assert result['closed'] and result['error'] is None
    final = result['final']
    assert final and final['llm_calls_count'] > 0
    assert final['total_tokens'] > 0
    json.dumps(final, allow_nan=False)
    assert all(math.isfinite(stage['runtime_seconds']) for stage in final['lifecycle'].values())

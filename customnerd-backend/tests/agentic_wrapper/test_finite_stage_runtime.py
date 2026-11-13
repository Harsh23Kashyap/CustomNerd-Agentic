import json
import pytest
from benchmarking import telemetry as t


@pytest.mark.parametrize('value', [float('inf'), float('-inf'), float('nan'),
                                  'bad', None, [], {}, 10 ** 1000])
def test_invalid_runtime_keeps_existing_stage(value):
    rid = 'invalid-runtime'
    t.begin_request(rid)
    try:
        t.add_stage_runtime('Retrieval', 2.5, request_id=rid)
        t.add_stage_runtime('Retrieval', value, request_id=rid)
        assert t._REQUESTS[rid]['lifecycle']['Retrieval']['runtime_seconds'] == 2.5
    finally:
        result = t.finalize_request(rid)
        json.dumps(result, allow_nan=False)


@pytest.mark.parametrize('value', [0, -1, 1.25, '2.5'])
def test_finite_runtime_accepts_float_convertible_values(value):
    rid = 'finite-runtime'
    t.begin_request(rid)
    try:
        t.add_stage_runtime('Retrieval', value, request_id=rid)
        assert t._REQUESTS[rid]['lifecycle']['Retrieval']['runtime_seconds'] == max(0, float(value))
    finally:
        result = t.finalize_request(rid)
        json.dumps(result, allow_nan=False)


def test_stage_sum_overflow_keeps_previous_finite_duration():
    rid = 'runtime-sum'
    t.begin_request(rid)
    try:
        t.add_stage_runtime('Retrieval', 1e308, request_id=rid)
        t.add_stage_runtime('Retrieval', 1e308, request_id=rid)
        assert t._REQUESTS[rid]['lifecycle']['Retrieval']['runtime_seconds'] == 1e308
    finally:
        result = t.finalize_request(rid)
        json.dumps(result, allow_nan=False)


def test_invalid_runtime_does_not_create_custom_stage():
    rid = 'runtime-custom'
    t.begin_request(rid)
    try:
        t.add_stage_runtime('Custom', float('inf'), request_id=rid)
        assert 'Custom' not in t._REQUESTS[rid]['lifecycle']
    finally:
        result = t.finalize_request(rid)
        json.dumps(result, allow_nan=False)

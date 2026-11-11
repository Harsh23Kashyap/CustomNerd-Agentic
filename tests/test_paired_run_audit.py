import copy
import importlib.util
import json
from pathlib import Path
import subprocess
import sys

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / 'scripts/verify_paired_runs.py'
spec = importlib.util.spec_from_file_location('audit_runs', SCRIPT)
v = importlib.util.module_from_spec(spec)
spec.loader.exec_module(v)
GOLD = b'QID,Created,QUESTION,GROUND_TRUTH\n1,2022-01-01,Question?,Truth\n'


def setup():
    gold = v.load_gold(GOLD)
    row = dict(gold[0], generated_answer='Saved answer', failed=False, api_error=None,
               models=['model-exact'], runtime_seconds=1.0, client_seconds=2.0,
               estimated_cost_usd=0.0, input_tokens=10, output_tokens=2,
               total_tokens=12, llm_calls_count=1)
    return gold, {mode: [dict(row, mode=mode)] for mode in ('off', 'rule')}


def test_complete():
    gold, arms = setup()
    result = v.audit(gold, arms, 'model-exact')
    assert result['structurally_complete'] and result['valid_pair_ids'] == ['1']
    assert 'Saved answer' not in json.dumps(result)


@pytest.mark.parametrize('field,value,code', [
    ('mode','other','wrong_mode'), ('question','Changed?','mismatch_question'),
    ('cutoff_date','2023-01-01','mismatch_cutoff_date'),
    ('ground_truth','Different','mismatch_ground_truth'),
    ('failed',True,'failed_or_unknown'), ('failed',0,'failed_or_unknown'),
    ('api_error','timeout','api_error_or_unknown'),
    ('generated_answer','   ','empty_answer'), ('generated_answer',None,'empty_answer'),
    ('models',[],'model_mismatch_or_unknown'), ('models',['model-exact-mini'],'model_mismatch_or_unknown'),
    ('models','model-exact','model_mismatch_or_unknown'),
    ('runtime_seconds',float('nan'),'invalid_runtime_seconds'),
    ('client_seconds',-1,'invalid_client_seconds'), ('runtime_seconds',10**400,'invalid_runtime_seconds'), ('estimated_cost_usd',True,'invalid_estimated_cost_usd'),
    ('input_tokens',1.5,'invalid_input_tokens'), ('output_tokens',True,'invalid_output_tokens'),
    ('total_tokens',11,'token_sum_mismatch'), ('llm_calls_count',2,'call_model_count_mismatch'),
])
def test_reject_bad_record(field, value, code):
    gold, arms = setup()
    arms['rule'][0][field] = value
    result = v.audit(gold, arms, 'model-exact')
    assert not result['structurally_complete'] and result['valid_pair_count'] == 0
    assert code in [i['code'] for i in result['issues']]


@pytest.mark.parametrize('field', ['failed','api_error','models','input_tokens','runtime_seconds'])
def test_missing_evidence_not_success(field):
    gold, arms = setup()
    del arms['off'][0][field]
    assert not v.audit(gold, arms, 'model-exact')['structurally_complete']


def test_duplicate_not_last_wins():
    gold, arms = setup()
    arms['off'].append(dict(arms['off'][0], question_id='001'))
    assert v.audit(gold, arms, 'model-exact')['valid_pair_count'] == 0


def test_missing_extra_invalid_and_nonobject():
    gold, arms = setup()
    arms['rule'] = [dict(arms['off'][0], question_id=2), {'question_id': True}, None]
    result = v.audit(gold, arms, 'model-exact')
    assert {i['code'] for i in result['issues']} == {'missing_id','unexpected_id','invalid_id','record_not_object'}


def test_unequal_order_and_normalized_id():
    gold, arms = setup()
    extra = dict(gold[0], question_id='2', question='Other?')
    gold.append(extra)
    for mode in arms:
        arms[mode].append(dict(arms[mode][0], **extra))
    arms['off'].reverse()
    arms['rule'][0]['question_id'] = 1
    assert v.audit(gold, arms, 'model-exact')['valid_pair_ids'] == ['1','2']


@pytest.mark.parametrize('raw', [b'[{"x":1,"x":2}]', b'[NaN]', b'{}', b'[Infinity]', b'invalid'])
def test_invalid_json(raw):
    with pytest.raises(ValueError):
        v.load_arm(raw)


@pytest.mark.parametrize('raw', [b'', GOLD + b'001,2022-01-01,Q,T\n',
    b'QID,Created,QUESTION,GROUND_TRUTH,QUESTION\n1,D,Q,T,Q\n',
    b'QID,Created,QUESTION,GROUND_TRUTH\n1,D,Q,T,extra\n',
    b'QID,Created,QUESTION,GROUND_TRUTH\n1,D,Q\n',
    b'QID,Created,QUESTION,GROUND_TRUTH\n0,D,Q,T\n'])
def test_invalid_gold(raw):
    with pytest.raises(ValueError):
        v.load_gold(raw)


def test_bom_and_title_fallback():
    raw = b'\xef\xbb\xbfQID,Created,Title,GROUND_TRUTH\n1,D, Q , T \n'
    assert v.load_gold(raw)[0]['question'] == 'Q'


def test_deterministic_no_mutation():
    gold, arms = setup()
    before = copy.deepcopy(arms)
    assert v.audit(gold, arms, 'model-exact') == v.audit(gold, arms, 'model-exact')
    assert arms == before


def test_cli_exit_hashes_and_preserve_bad_input(tmp_path):
    gold, arms = setup()
    (tmp_path / 'gold.csv').write_bytes(GOLD)
    for mode in arms:
        (tmp_path / (mode + '.json')).write_text(json.dumps(arms[mode]))
    report = tmp_path / 'report.json'
    args = [sys.executable, str(SCRIPT), '--gold',str(tmp_path/'gold.csv'), '--off',str(tmp_path/'off.json'),
            '--rule',str(tmp_path/'rule.json'), '--expected-model','model-exact','--report',str(report)]
    assert subprocess.run(args, capture_output=True).returncode == 0
    previous = report.read_bytes()
    assert len(json.loads(previous)['source_sha256']['gold']) == 64
    (tmp_path / 'rule.json').write_text('[]')
    assert subprocess.run(args, capture_output=True).returncode == 1
    (tmp_path / 'rule.json').write_text('broken')
    previous = report.read_bytes()
    assert subprocess.run(args, capture_output=True).returncode == 2
    assert report.read_bytes() == previous
    args[-1] = str(tmp_path/'off.json')
    assert subprocess.run(args, capture_output=True).returncode == 2


def test_expected_model_required():
    gold, arms = setup()
    with pytest.raises(ValueError):
        v.audit(gold, arms, '')

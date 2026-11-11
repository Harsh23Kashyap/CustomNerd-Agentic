#!/usr/bin/env python3
"""Offline structural gate for gold CSV plus saved off/rule run records.

No provider calls, inference, scoring, statistical testing or authenticity proof.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import math
import os
from pathlib import Path
import tempfile


class InvalidInput(ValueError):
    pass


def _id(value):
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise InvalidInput('ID must be a positive integer or digit string')
    text = str(value).strip()
    if not text.isascii() or not text.isdigit() or int(text) <= 0:
        raise InvalidInput('ID must be a positive integer or digit string')
    return str(int(text))


def load_gold(raw):
    reader = csv.DictReader(io.StringIO(raw.decode('utf-8-sig'), newline=''))
    fields = reader.fieldnames or []
    if len(fields) != len(set(fields)) or not {'QID', 'Created', 'GROUND_TRUTH'} <= set(fields):
        raise InvalidInput('gold requires unique headers QID, Created, GROUND_TRUTH')
    if 'QUESTION' not in fields and 'Title' not in fields:
        raise InvalidInput('gold requires QUESTION or Title')
    result = []
    for row in reader:
        if None in row or any(v is None for v in row.values()):
            raise InvalidInput('gold contains a malformed CSV row')
        result.append({'question_id': _id(row['QID']),
                       'question': (row.get('QUESTION') or row.get('Title') or '').strip(),
                       'cutoff_date': row['Created'].strip(),
                       'ground_truth': row['GROUND_TRUTH'].strip()})
    if not result or any(not r[k] for r in result for k in ('question', 'cutoff_date', 'ground_truth')):
        raise InvalidInput('gold must contain nonempty question, cutoff and truth')
    if len({r['question_id'] for r in result}) != len(result):
        raise InvalidInput('gold contains duplicate normalized IDs')
    return result


def _object(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise InvalidInput('duplicate JSON object key')
        obj[key] = value
    return obj


def load_arm(raw):
    def reject_constant(_):
        raise InvalidInput('nonfinite JSON literal')
    value = json.loads(raw, object_pairs_hook=_object, parse_constant=reject_constant)
    if not isinstance(value, list):
        raise InvalidInput('run JSON must be an array')
    return value


def _nonnegative_finite(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(value) and value >= 0
    except OverflowError:
        return False


def audit(gold, arms, expected_model):
    """Return a deterministic, answer-free report. Invalid gold raises."""
    if not isinstance(expected_model, str) or not expected_model.strip():
        raise InvalidInput('expected model must be explicit and nonempty')
    expected = {r['question_id']: r for r in gold}
    if not expected or len(expected) != len(gold):
        raise InvalidInput('gold must have unique IDs')
    issues, valid, counts = [], {}, {}
    for mode in ('off', 'rule'):
        records = arms[mode]
        if not isinstance(records, list):
            raise InvalidInput('run JSON must be an array')
        indexed = {}
        bad = set()
        for pos, record in enumerate(records, 1):
            if not isinstance(record, dict):
                issues.append({'arm': mode, 'position': pos, 'code': 'record_not_object'})
                continue
            try:
                qid = _id(record.get('question_id'))
            except InvalidInput:
                issues.append({'arm': mode, 'position': pos, 'code': 'invalid_id'})
                continue
            if qid in indexed:
                bad.add(qid)
                issues.append({'arm': mode, 'id': qid, 'code': 'duplicate_id'})
            else:
                indexed[qid] = record
        for qid in sorted(set(indexed) - set(expected), key=int):
            issues.append({'arm': mode, 'id': qid, 'code': 'unexpected_id'})
        for qid, reference in expected.items():
            record = indexed.get(qid)
            if record is None:
                issues.append({'arm': mode, 'id': qid, 'code': 'missing_id'})
                continue
            codes = []
            if record.get('mode') != mode:
                codes.append('wrong_mode')
            for key in ('question', 'cutoff_date', 'ground_truth'):
                if record.get(key) != reference[key]:
                    codes.append('mismatch_' + key)
            if record.get('failed') is not False:
                codes.append('failed_or_unknown')
            if record.get('api_error') not in (None, '') or 'api_error' not in record:
                codes.append('api_error_or_unknown')
            if not isinstance(record.get('generated_answer'), str) or not record['generated_answer'].strip():
                codes.append('empty_answer')
            models = record.get('models')
            if not isinstance(models, list) or not models or any(m != expected_model for m in models):
                codes.append('model_mismatch_or_unknown')
            for key in ('runtime_seconds', 'client_seconds', 'estimated_cost_usd'):
                value = record.get(key)
                if not _nonnegative_finite(value):
                    codes.append('invalid_' + key)
            for key in ('input_tokens', 'output_tokens', 'total_tokens', 'llm_calls_count'):
                value = record.get(key)
                if type(value) is not int or value < 0:
                    codes.append('invalid_' + key)
            if not any(c in codes for c in ('invalid_input_tokens', 'invalid_output_tokens', 'invalid_total_tokens')):
                if record['input_tokens'] + record['output_tokens'] != record['total_tokens']:
                    codes.append('token_sum_mismatch')
            if type(record.get('llm_calls_count')) is int and isinstance(models, list) and record['llm_calls_count'] != len(models):
                codes.append('call_model_count_mismatch')
            for code in codes:
                issues.append({'arm': mode, 'id': qid, 'code': code})
            if codes:
                bad.add(qid)
        valid[mode] = set(indexed) & set(expected) - bad
        counts[mode] = {'records': len(records), 'unique_ids': len(indexed), 'valid_expected': len(valid[mode])}
    paired = valid['off'] & valid['rule']
    return {'schema_version': 1, 'structurally_complete': not issues,
            'expected_model': expected_model, 'expected_count': len(expected), 'arms': counts,
            'valid_pair_count': len(paired), 'valid_pair_ids': sorted(paired, key=int), 'issues': issues,
            'limits': ['Local record consistency only, not provenance or authenticity.',
                       'No answer quality, citation validity, model execution or fairness verification.',
                       'Reported costs may be estimates or zero placeholders, not billing evidence.',
                       'No scores, ratios or significance tests are calculated.']}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--gold', required=True, type=Path)
    parser.add_argument('--off', required=True, type=Path)
    parser.add_argument('--rule', required=True, type=Path)
    parser.add_argument('--expected-model', required=True)
    parser.add_argument('--report', required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        sources = {'gold': args.gold, 'off': args.off, 'rule': args.rule}
        if len({p.resolve() for p in sources.values()}) != 3:
            raise InvalidInput('three distinct source files required')
        if args.report.resolve() in {p.resolve() for p in sources.values()}:
            raise InvalidInput('report must not overwrite a source')
        raw = {k: p.read_bytes() for k, p in sources.items()}
        report = audit(load_gold(raw['gold']), {k: load_arm(raw[k]) for k in ('off', 'rule')}, args.expected_model)
        report['source_sha256'] = {k: hashlib.sha256(v).hexdigest() for k, v in raw.items()}
        # Replace atomically. Never truncate a previous report on bad inputs.
        with tempfile.NamedTemporaryFile('w', encoding='utf-8', dir=args.report.parent, delete=False) as out:
            temporary = Path(out.name)
            try:
                json.dump(report, out, indent=2, ensure_ascii=False, allow_nan=False)
                out.write('\n')
            except BaseException:
                temporary.unlink(missing_ok=True)
                raise
        try:
            os.replace(temporary, args.report)
        finally:
            temporary.unlink(missing_ok=True)
    except (OSError, ValueError, UnicodeError) as exc:
        # Do not echo input text, answers or local source paths into logs.
        print('invalid input or report I/O: ' + type(exc).__name__)
        return 2
    print(f"structurally_complete={report['structurally_complete']} valid_pairs={report['valid_pair_count']}/{report['expected_count']}")
    return 0 if report['structurally_complete'] else 1


if __name__ == '__main__':
    raise SystemExit(main())

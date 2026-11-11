# Offline paired-run audit

Before calculating paired statistics, check the saved underlying records against
the intended gold CSV. This is a standalone standard-library tool. It does not
start the backend, load credentials, contact a model or change source records.
It does not replace `paired_stats.py` or perform significance tests.

```sh
python scripts/verify_paired_runs.py \
  --gold gold.csv --off off.json --rule rule.json \
  --expected-model EXACT_MODEL_ID --report audit.json
```

Use the explicit model ID intended for this comparison, not a wildcard or prefix.
Run the tool from any directory using an appropriate script path. Python 3.10+
is required. Install no packages for the tool itself. Pytest is needed for tests:

```sh
python -m pytest -q tests/test_paired_run_audit.py
```

## Supported inputs

Gold CSV uses the existing evaluation loader's `QID`, `Created`, `QUESTION`
(or `Title` fallback), and `GROUND_TRUTH` fields. Gold text is trimmed like that
loader; each field must be nonempty. Positive integer IDs and digit strings are
normalized, so `001` and `1` are the same ID. Duplicate gold IDs/headers,
missing/extra CSV cells, and empty gold sets are invalid inputs.

Each arm is a JSON array in the saved comparison runner's record format, not a
metrics CSV or a workbook. IDs are matched, never zipped by row position. Every
expected ID must occur exactly once per arm, with no unexpected IDs. Records
must have the arm's mode, exact gold question/cutoff/truth, a nonblank generated
answer, `failed: false`, an explicitly empty/null `api_error`, and a nonempty
`models` list containing only the exact expected model ID. `llm_calls_count`
must equal that list's length.

`runtime_seconds`, `client_seconds`, `estimated_cost_usd` must be finite,
nonnegative numbers, not booleans. `input_tokens`, `output_tokens`, `total_tokens`
and `llm_calls_count` must be nonnegative integers; total tokens must equal
input plus output. This contract deliberately rejects incomplete telemetry. It
does not infer missing values as zero. Extra record fields, including scores,
are left unused, not validated. Scores such as STS are not prerequisites and
no scientific or answer-quality claim follows from passing this audit.

JSON duplicate object keys and nonfinite literals are rejected instead of
accepting the parser's last value. The tool reads all three files into memory;
there is no file-size quota or streaming mode. Use only local files you intend
to inspect. No private benchmark data is bundled with this tool.

## Output and exit status

- `0`: every expected pair satisfies this structural contract.
- `1`: valid input containers, but coverage or record checks failed.
- `2`: input parsing/schema, distinct-source-path, or report I/O failure.

Exit 0/1 replaces the report atomically after serialization. An invalid input
leaves an existing report unchanged, so always check the exit status: a prior
report may otherwise look current. Existing output directories must exist.
Report paths must not resolve to a source path. Other existing report files are
replaced. No source content is edited. Atomic replacement is not a durability
or multi-writer guarantee; use one writer per report path.

The JSON report includes source SHA-256 hashes of the bytes actually inspected,
counts, valid pair IDs, and compact issue codes/IDs or positions. It omits source
paths, answers, questions, truths and API error text. IDs/hashes may still be
sensitive; do not publish a real report without checking its audience. Hashes
identify inputs, not their author or the authenticity of their contents.

A valid pair means only that the two saved records meet the stated checks.
Matching self-reported model names cannot prove what ran. Identical gold fields
cannot prove retrieval, prompt, corpus, software or search settings were equal.
A nonempty answer is not a correct answer. Reported cost may be an estimate or
a zero placeholder, never a verified bill. This tool cannot establish citation
validity, answer quality, benchmark fairness or statistical significance.

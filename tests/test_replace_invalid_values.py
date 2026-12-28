"""replace_invalid_values must not let non-finite floats reach JSON output.

Extracted from source: importing helper_functions needs the full backend stack.
"""
import ast
import json
import math
from pathlib import Path

SRC = Path(__file__).resolve().parent.parent / "customnerd-backend" / "helper_functions.py"


def _fn():
    tree = ast.parse(SRC.read_text())
    fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "replace_invalid_values")
    ns = {"math": math}
    exec(compile(ast.Module([fn], []), str(SRC), "exec"), ns)
    return ns["replace_invalid_values"]


def test_non_finite_and_null_spellings_become_not_detected():
    clean = _fn()
    out = clean({"a": float("inf"), "b": [float("-inf")], "c": (float("nan"),),
                 "d": "NULL", "e": " None ", "f": 1.5, "g": "real"})
    assert out == {"a": "Not Detected", "b": ["Not Detected"], "c": ("Not Detected",),
                   "d": "Not Detected", "e": "Not Detected", "f": 1.5, "g": "real"}
    # Strict JSON: no Infinity/NaN tokens.
    json.dumps(out, allow_nan=False)

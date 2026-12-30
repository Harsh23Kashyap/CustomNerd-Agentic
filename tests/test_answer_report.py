import os
import sys

sys.path.insert(
    0,
    os.path.join(os.path.dirname(__file__), "..", "customnerd-backend"),
)

from answer_report import answer_to_markdown  # noqa: E402

RESULT = {
    "end_output": "Vitamin D helps modestly [1].",
    "citations_obj": [
        {
            "title": "Vitamin D trial",
            "authors": ["Smith, J.", "Doe, A."],
            "journal": "BMJ",
            "date": "2024-03-01",
            "doi": "https://doi.org/10.1000/xyz",
            "abstract": "A trial abstract.",
        },
        {"title": "Not Detected"},
        "Not Found",
    ],
    "duration_seconds": 12.5,
    "llm_total_tokens": 1234,
    "llm_cost_usd_estimate": 0.02,
}


def test_report_has_question_answer_numbered_refs():
    md = answer_to_markdown("Does vitamin D help?", RESULT)
    assert "# Does vitamin D help?" in md
    assert "Vitamin D helps modestly [1]." in md
    assert "1. Smith, J., Doe, A." in md
    assert "Vitamin D trial" in md and "BMJ" in md
    assert "https://doi.org/10.1000/xyz" in md
    assert "Not Detected" not in md and "Not Found" not in md


def test_report_telemetry_footer_only_when_present():
    assert "1234 tokens" in answer_to_markdown("Q?", RESULT)
    bare = answer_to_markdown("Q?", {"end_output": "A.", "citations_obj": []})
    assert "tokens" not in bare
    assert "## References" not in bare


def test_report_tolerates_missing_fields():
    md = answer_to_markdown("", {})
    assert "Untitled question" in md


def test_endpoint_wiring_in_main():
    main = os.path.join(
        os.path.dirname(__file__), "..", "customnerd-backend", "main.py"
    )
    if not os.path.exists(main):
        return
    src = open(main, encoding="utf-8").read()
    assert "/export_answer_report" in src
    assert "answer_report" in src

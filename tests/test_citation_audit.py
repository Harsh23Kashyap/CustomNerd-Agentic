import os
import sys

sys.path.insert(
    0, os.path.join(os.path.dirname(__file__), "..", "customnerd-backend")
)

from citation_audit import audit_citations  # noqa: E402

CITES = [
    {"title": "Pooling guide", "doi": "10.1/abc", "url": "https://example.com/p"},
    {"title": "Cache notes", "url": "https://example.com/c"},
    {"title": "Pooling guide copy", "doi": "https://doi.org/10.1/ABC"},
    {"title": "Orphan paper"},
]


def test_clean_answer():
    out = audit_citations("Pool [1]. Cache [2].", CITES[:2])
    assert out["ok"] is True
    assert out["referenced"] == [1, 2]
    assert out["missing"] == [] and out["uncited"] == []


def test_missing_and_uncited():
    out = audit_citations("Pool [1] and more [5].", CITES)
    assert out["ok"] is False
    assert out["missing"] == [5]
    assert out["uncited"] == [2, 3, 4]


def test_ranges_and_groups():
    out = audit_citations("Both [1, 2] and range [2-3].", CITES[:3])
    assert out["referenced"] == [1, 2, 3]


def test_duplicate_doi_and_unlinked():
    out = audit_citations("Pool [1].", CITES)
    assert out["duplicate_citations"] == [[1, 3]]
    assert out["citations_without_link"] == [4]


def test_no_citations():
    out = audit_citations("No refs here.", [])
    assert out["ok"] is True
    assert out["citation_count"] == 0
    out = audit_citations("Claim [1].", [])
    assert out["ok"] is False and out["missing"] == [1]


def test_endpoint_wiring_in_main():
    main = os.path.join(
        os.path.dirname(__file__), "..", "customnerd-backend", "main.py"
    )
    if not os.path.exists(main):
        return
    src = open(main, encoding="utf-8").read()
    assert "/audit_citations" in src
    assert "citation_audit" in src


REAL_ANSWER = """Solar panels convert light into electricity [1].

Wind turbines convert wind into electricity [2].

## References

[1] IEA. Renewables 2024. 2024.
[2] IRENA. Wind report. 2024.
[3] Some other paper. 2024.

**Disclaimer:** CustomNerd is an exploratory tool.
"""


def test_reference_list_markers_do_not_count_as_inline_citations():
    cites = [
        {"title": "Renewables 2024", "doi": "10.1/a"},
        {"title": "Wind report", "doi": "10.1/b"},
        {"title": "Some other paper", "doi": "10.1/c"},
    ]
    report = audit_citations(REAL_ANSWER, cites)
    assert report["uncited"] == [3], report
    assert report["missing"] == [], report

COLON_ANSWER = (
    "Panels produced 3% of global electricity in 2023 [1].\n\n"
    "References:\n\n"
    "[1] IEA. Renewables 2024. 2024.\n"
    "[2] Other paper. 2024.\n\n"
    "**Disclaimer:** This response is for informational purposes only and is not a substitute for professional medical advice. Always consult with a qualified healthcare provider before making any decisions regarding your health.\n"
)


def test_colon_references_heading_markers_are_not_inline_citations():
    cites = [{"title": "Renewables 2024", "doi": "10.1/a"}, {"title": "Other paper", "doi": "10.1/b"}]
    report = audit_citations(COLON_ANSWER, cites)
    assert report["uncited"] == [2], report

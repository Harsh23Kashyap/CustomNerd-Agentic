import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "customnerd-backend"))
from claim_coverage import claim_coverage, split_sentences

def test_split_keeps_decimals_and_abbreviations():
    s = split_sentences("Dr. Lee found a 0.91 score. It held in the U.S. cohort.")
    assert len(s) == 2 and "0.91" in s[0]

def test_coverage_counts_cited_claims():
    r = claim_coverage("Accuracy rose to 91% in 2024 [1]. The model is faster than the baseline. Results were consistent [2, 3].")
    assert r["claim_sentences"] == 3 and r["cited_claim_sentences"] == 2
    assert r["coverage"] == round(2/3, 4)
    assert len(r["uncited_claims"]) == 1 and "faster" in r["uncited_claims"][0]["text"]

def test_questions_and_headings_are_not_claims():
    r = claim_coverage("# Summary\nWhat changed? Accuracy rose to 91% [1].")
    assert r["claim_sentences"] == 1 and r["coverage"] == 1.0

def test_numeric_uncited_flagged_with_reason():
    r = claim_coverage("The trial enrolled 420 patients over 6 months.")
    assert r["uncited_claims"][0]["reasons"] and "number" in r["uncited_claims"][0]["reasons"]

def test_empty_answer():
    r = claim_coverage("")
    assert r["claim_sentences"] == 0 and r["coverage"] is None and r["uncited_claims"] == []

def test_markers_collected():
    r = claim_coverage("A holds [1, 3-5]. B holds too [2].")
    assert r["citation_markers"] == [1,2,3,4,5]

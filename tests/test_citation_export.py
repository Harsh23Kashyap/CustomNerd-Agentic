"""BibTeX/RIS export of citations_obj articles."""
import json
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent / "customnerd-backend"
sys.path.insert(0, str(BACKEND))

from citation_export import articles_to_bibtex, articles_to_ris, main  # noqa: E402

ARTICLES = [
    {"title": "Vitamin D & Bone_Health: 100% Evidence",
     "author_name": "Smith, Jane; Doe, John",
     "journal": "J Nutr", "date": "2024-03-01",
     "doi": "10.1000/xyz123", "url": "https://example.org/a",
     "abstract": "We studied {vitamin} D.", "id": "12345"},
    # duplicate DOI (different case / prefix) must collapse
    {"title": "Vitamin D duplicate", "doi": "https://doi.org/10.1000/XYZ123"},
    {"title": "Sleep and Memory", "authors": [{"name": "Ada Lovelace"}],
     "date": "2023", "url": "https://example.org/b"},
    {"title": "", "doi": ""},          # no identity: skipped
    "Not Found",                        # citations_obj fallback shape: skipped
]


def test_bibtex_entries_keys_escaping_and_dedupe():
    out = articles_to_bibtex(ARTICLES)
    assert out.count("@article{") == 2
    assert "@article{smith2024vitamin," in out
    assert r"Vitamin D \& Bone\_Health: 100\% Evidence" in out
    assert "author = {Smith, Jane and Doe, John}" in out
    assert "journal = {J Nutr}" in out
    assert "year = {2024}" in out
    assert "doi = {10.1000/xyz123}" in out
    assert "@article{lovelace2023sleep," in out
    assert "author = {Ada Lovelace}" in out


def test_bibtex_citekeys_are_unique():
    dup = [dict(ARTICLES[2], id="111"), dict(ARTICLES[2], id="222", url="https://example.org/c")]
    out = articles_to_bibtex(dup)
    assert "@article{lovelace2023sleep," in out
    assert "@article{lovelace2023sleepb," in out


def test_ris_entries():
    out = articles_to_ris(ARTICLES)
    assert out.count("TY  - JOUR") == 2
    assert "TI  - Vitamin D & Bone_Health: 100% Evidence" in out
    assert "AU  - Smith, Jane" in out and "AU  - Doe, John" in out
    assert "PY  - 2024" in out
    assert "DO  - 10.1000/xyz123" in out
    assert out.rstrip().endswith("ER  -")


def test_cli_reads_citations_obj_json(tmp_path, capsys):
    src = tmp_path / "citations.json"
    src.write_text(json.dumps({"citations_obj": ARTICLES}))
    assert main([str(src), "--format", "ris"]) == 0
    assert "TY  - JOUR" in capsys.readouterr().out


def test_export_endpoint_is_wired_in_main():
    src = (BACKEND / "main.py").read_text()
    assert '@app.post("/export_citations")' in src
    assert "articles_to_bibtex" in src and "articles_to_ris" in src

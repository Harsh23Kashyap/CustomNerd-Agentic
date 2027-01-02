"""Render one answer result as a shareable Markdown report.

Standard library only. Input is the result_object shape produced by
main.py: {"end_output", "citations_obj": [...], optional telemetry
"duration_seconds" / "llm_total_tokens" / "llm_cost_usd_estimate"}.
Complements citation_export.py (BibTeX/RIS): this is the human-readable
question + answer + numbered references document.
"""

from __future__ import annotations

import re
from typing import Any, List

_SKIP = {"", "not found", "not detected", "none", "null"}


_REF_HEADER = re.compile(r"(?im)^(#{1,6}\s*)?references\s*:?[\t ]*$")
_DISCLAIMER = re.compile(r"(?im)^\s*(\*\*)?disclaimer(\*\*)?\s*:?[\t ]*")


def split_answer(text: Any) -> tuple:
    """Split a final answer into (body, references block, disclaimer).

    A real answer ends with a numbered References list and a Disclaimer
    line. Both belong to the answer, not to the prose: exporting them
    twice, or counting them as content, is what this split prevents.
    """
    text = str(text or "")
    disclaimer = ""
    m = _DISCLAIMER.search(text)
    if m:
        disclaimer = text[m.start():].strip()
        text = text[: m.start()].rstrip()
    refs = ""
    h = _REF_HEADER.search(text)
    if h:
        refs = text[h.end():].strip()
        text = text[: h.start()].rstrip()
    return text, refs, disclaimer


def _clean(value: Any) -> str:
    if value is None:
        return ""
    text = str(value).strip()
    return "" if text.lower() in _SKIP else text


def _citations(result: dict) -> List[dict]:
    raw = result.get("citations_obj") or []
    if not isinstance(raw, list):
        return []
    return [
        c for c in raw if isinstance(c, dict) and _clean(c.get("title"))
    ]


def _ref_line(index: int, cite: dict) -> str:
    authors = cite.get("authors") or cite.get("author_name") or cite.get("author")
    if isinstance(authors, list):
        authors = ", ".join(_clean(a) for a in authors if _clean(a))
    parts = [_clean(authors), _clean(cite.get("title"))]
    tail = " ".join(
        p for p in (_clean(cite.get("journal")), _clean(cite.get("date"))) if p
    )
    if tail:
        parts.append(tail)
    line = ". ".join(p for p in parts if p)
    doi = _clean(cite.get("doi"))
    url = _clean(cite.get("url"))
    if doi:
        link = doi if doi.startswith("http") else f"https://doi.org/{doi}"
        line += f" [{link}]({link})"
    elif url:
        line += f" [{url}]({url})"
    abstract = _clean(cite.get("abstract"))
    if abstract:
        line += f"\n   > {abstract}"
    return f"{index}. {line}"


def answer_to_markdown(question: str, result: Any) -> str:
    if not isinstance(result, dict):
        result = {}
    title = _clean(question) or "Untitled question"
    blocks = [f"# {title}"]
    answer = _clean(result.get("end_output") or result.get("final_output"))
    body, refs, disclaimer = split_answer(answer)
    if body:
        blocks.append(body)
    cites = _citations(result)
    if refs:
        blocks.append("## References")
        blocks.append(refs)
    elif cites:
        blocks.append("## References")
        blocks.append(
            "\n".join(_ref_line(i, c) for i, c in enumerate(cites, 1))
        )
    if disclaimer:
        blocks.append(disclaimer)
    meta = []
    if result.get("duration_seconds") is not None:
        meta.append(f"{result['duration_seconds']}s")
    if result.get("llm_total_tokens") is not None:
        meta.append(f"{result['llm_total_tokens']} tokens")
    if result.get("llm_cost_usd_estimate") is not None:
        meta.append(f"${result['llm_cost_usd_estimate']} estimated LLM cost")
    if meta:
        blocks.append("---\n\n_" + " · ".join(meta) + "_")
    return "\n\n".join(blocks) + "\n"

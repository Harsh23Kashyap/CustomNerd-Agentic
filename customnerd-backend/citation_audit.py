"""Audit an answer's inline citation markers against its citation list.

Standard library only. The answer text cites sources as [1], [1, 2] or
[2-4] (1-based into citations_obj, the shape the pipeline already
returns). Nothing previously checked that those markers line up: a
marker past the end of the list, a listed source never cited, the same
paper listed twice under one DOI, or a citation with no link at all all
shipped silently. This reports each, without judging the prose.
"""

from __future__ import annotations

import re
from typing import Any, Iterable

_SKIP = {"", "not found", "not detected", "none", "null"}
_MARKER = re.compile(r"\[([0-9][0-9,\s\-–]*)\]")
_REF_HEADER = re.compile(r"(?im)^(#{1,6}\s*)?references\s*:?[\t ]*$")
_DISCLAIMER = re.compile(r"(?im)^\s*(\*\*)?disclaimer(\*\*)?\s*:?[\t ]*")


def answer_body(text: Any) -> str:
    """The answer prose only.

    A real answer ends with a numbered References list and a Disclaimer.
    Every "[1]" in that list would otherwise read as an inline citation and
    make every listed source look cited, so the body stops at the
    References heading (or the disclaimer when there is no heading).
    """
    text = str(text or "")
    m = _DISCLAIMER.search(text)
    if m:
        text = text[: m.start()]
    h = _REF_HEADER.search(text)
    if h:
        text = text[: h.start()]
    return text


def _clean(value: Any) -> str:
    if value is None:
        return ""
    text = str(value).strip()
    return "" if text.lower() in _SKIP else text


def _citations(raw: Any) -> list[dict]:
    if not isinstance(raw, list):
        return []
    return [c for c in raw if isinstance(c, dict) and _clean(c.get("title"))]


def referenced_markers(answer: Any) -> list[int]:
    found: set[int] = set()
    for group in _MARKER.findall(_clean(answer_body(answer))):
        for part in group.split(","):
            part = part.strip().replace("–", "-")
            if not part:
                continue
            if "-" in part:
                lo, _, hi = part.partition("-")
                try:
                    lo_i, hi_i = int(lo), int(hi)
                except ValueError:
                    continue
                # Cap runaway ranges like [1-9999] in pasted text.
                if 0 < lo_i <= hi_i <= lo_i + 100:
                    found.update(range(lo_i, hi_i + 1))
            elif part.isdigit():
                found.add(int(part))
    return sorted(n for n in found if n > 0)


def _doi_key(cite: dict) -> str:
    doi = _clean(cite.get("doi")).lower()
    for prefix in ("https://doi.org/", "http://doi.org/", "doi:"):
        doi = doi.removeprefix(prefix)
    return doi.strip()


def _identity(cite: dict) -> str:
    doi = _doi_key(cite)
    if doi:
        return f"doi:{doi}"
    url = _clean(cite.get("url")).lower().rstrip("/")
    if url:
        return f"url:{url}"
    return "title:" + re.sub(r"[^a-z0-9]+", " ", _clean(cite.get("title")).lower()).strip()


def audit_citations(answer: Any, citations: Iterable[Any] | Any) -> dict:
    cites = _citations(citations)
    referenced = referenced_markers(answer)
    missing = [n for n in referenced if n > len(cites)]
    uncited = [i for i in range(1, len(cites) + 1) if i not in set(referenced)]

    by_identity: dict[str, list[int]] = {}
    for i, cite in enumerate(cites, 1):
        by_identity.setdefault(_identity(cite), []).append(i)
    duplicates = sorted(
        group for group in by_identity.values() if len(group) > 1
    )
    without_link = [
        i
        for i, cite in enumerate(cites, 1)
        if not _clean(cite.get("doi")) and not _clean(cite.get("url"))
    ]
    return {
        "ok": not missing,
        "citation_count": len(cites),
        "referenced": referenced,
        "missing": missing,
        "uncited": uncited,
        "duplicate_citations": duplicates,
        "citations_without_link": without_link,
        "coverage": (
            round((len(cites) - len(uncited)) / len(cites), 4) if cites else 1.0
        ),
    }

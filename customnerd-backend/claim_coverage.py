"""Claim-level citation coverage for a generated answer.

Standard library only. The citation audit checks that [n] markers line
up with the citation list; this checks the other direction: which
claim-like sentences carry no marker at all, so an answer that cites
two sentences and asserts five more is visible before it ships.
Headings and questions are not claims. This is a surface heuristic,
not a verifier: it points at sentences to re-check, it does not judge
whether a cited sentence is actually supported.
"""

from __future__ import annotations

import re
from typing import Any

_ABBREV = re.compile(r"\b(Dr|Mr|Mrs|Ms|Prof|Fig|Eq|No|vs|e\.g|i\.e|U\.S|U\.K)\.", re.I)
_MARKER = re.compile(r"\[(\d+(?:\s*[-,]\s*\d+)*)\]")
_NUMBER = re.compile(r"\d")
_COMPARATIVE = re.compile(
    r"\b(more|less|higher|lower|faster|slower|better|worse|greater|"
    r"increas\w+|decreas\w+|reduc\w+|improv\w+|outperform\w+)\b", re.I)


_REF_HEADER = re.compile(r"(?im)^(#{1,6}\s*)?references\s*:?[\t ]*$")
_DISCLAIMER = re.compile(r"(?im)^\s*(\*\*)?disclaimer(\*\*)?\s*:?[\t ]*")


def answer_body(text: Any) -> str:
    """The answer prose only.

    A real answer ends with a numbered References list and a Disclaimer.
    Reference entries and disclaimer sentences are not claims about the
    world, so counting them skews coverage; the body stops at the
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


def split_sentences(text: str) -> list[str]:
    lines = [ln for ln in (text or "").splitlines() if not ln.strip().startswith("#")]
    text = re.sub(r"\s+", " ", " ".join(lines)).strip()
    if not text:
        return []
    protected = _ABBREV.sub(lambda m: m.group(0).replace(".", "\x00"), text)
    protected = re.sub(r"(\d)\.(\d)", lambda m: m.group(1) + "\x00" + m.group(2), protected)
    parts = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(])", protected)
    return [p.replace("\x00", ".").strip() for p in parts if p.strip()]


def _markers(sentence: str) -> list[int]:
    out: list[int] = []
    for group in _MARKER.findall(sentence):
        for part in group.split(","):
            part = part.strip()
            if "-" in part:
                lo, hi = part.split("-", 1)
                if lo.strip().isdigit() and hi.strip().isdigit():
                    out.extend(range(int(lo), int(hi) + 1))
            elif part.isdigit():
                out.append(int(part))
    return out


def _is_claim(sentence: str) -> bool:
    s = sentence.strip().lstrip("#>-* ").strip()
    if not s or s.endswith("?"):
        return False
    if sentence.strip().startswith("#"):
        return False
    words = re.findall(r"[A-Za-z']+", s)
    return len(words) >= 3


def claim_coverage(answer: Any) -> dict:
    sentences = split_sentences(answer_body(answer))
    claims, uncited, markers = [], [], set()
    for sentence in sentences:
        found = _markers(sentence)
        markers.update(found)
        if not _is_claim(sentence):
            continue
        claims.append(sentence)
        if not found:
            reasons = []
            if _NUMBER.search(sentence):
                reasons.append("number")
            if _COMPARATIVE.search(sentence):
                reasons.append("comparative")
            uncited.append({"text": sentence, "reasons": reasons or ["assertion"]})
    total = len(claims)
    cited = total - len(uncited)
    return {
        "sentences": len(sentences),
        "claim_sentences": total,
        "cited_claim_sentences": cited,
        "coverage": round(cited / total, 4) if total else None,
        "citation_markers": sorted(markers),
        "uncited_claims": uncited,
    }

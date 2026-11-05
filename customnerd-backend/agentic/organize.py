"""Fast organize: map Entrez PubmedArticle records to the article schema with
no LLM call (ported from the agentic prototype, agent/tools/organize.py at
fbf8960). Records that do not look like PubMed stay unmapped and go through
the original LLM organize.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

_REVIEW_TYPES = ("review", "systematic review", "meta-analysis", "scoping review")


def looks_like_pubmed(article: Any) -> bool:
    return isinstance(article, dict) and isinstance(article.get("MedlineCitation"), dict)


def _text(value: Any) -> str:
    """Bio.Entrez StringElement / list / dict -> plain str."""
    if value is None:
        return ""
    if isinstance(value, list):
        return " ".join(p for p in (_text(v) for v in value) if p).strip()
    if isinstance(value, dict):
        return str(value.get("#text") or value.get("text") or "").strip()
    return str(value).strip()


def _abstract(art: Dict[str, Any]) -> str:
    abstract = art.get("Abstract")
    if isinstance(abstract, dict):
        parts = abstract.get("AbstractText")
        if isinstance(parts, list):
            chunks = []
            for part in parts:
                label = getattr(part, "attributes", {}).get("Label") if hasattr(part, "attributes") else None
                body = _text(part)
                if body:
                    chunks.append(f"{label}: {body}" if label else body)
            return " ".join(chunks).strip()
        return _text(parts)
    return _text(abstract)


def _pub_date(journal: Dict[str, Any], art: Dict[str, Any]) -> str:
    pub = ((journal.get("JournalIssue") or {}).get("PubDate") or {}) if isinstance(journal, dict) else {}
    parts = [_text(pub.get(k)) for k in ("Year", "Month", "Day")]
    date = "-".join(p for p in parts if p) or _text(pub.get("MedlineDate"))
    if not date:
        dates = art.get("ArticleDate") or []
        if isinstance(dates, list) and dates and isinstance(dates[0], dict):
            date = "-".join(p for p in (_text(dates[0].get(k)) for k in ("Year", "Month", "Day")) if p)
    return date


def _publication_type(art: Dict[str, Any]) -> str:
    types = [_text(t).lower() for t in (art.get("PublicationTypeList") or [])]
    return "review" if any(t in _REVIEW_TYPES for t in types) else "study"


def fast_organize_pubmed(article: Dict[str, Any]) -> Dict[str, Any]:
    """Entrez record -> the same keys organize_database_articles returns."""
    mc = article.get("MedlineCitation") or {}
    art = mc.get("Article") or {}
    journal = art.get("Journal") or {}
    pmid = _text(mc.get("PMID"))
    title = _text(art.get("ArticleTitle"))
    abstract = _abstract(art)
    authors = []
    for a in (art.get("AuthorList") or [])[:8]:
        if isinstance(a, dict):
            last = _text(a.get("LastName")) or _text(a.get("CollectiveName"))
            initials = _text(a.get("Initials"))
            if last:
                authors.append(f"{last} {initials}".strip())
    doi = ""
    for id_obj in ((article.get("PubmedData") or {}).get("ArticleIdList") or []):
        attrs = getattr(id_obj, "attributes", None) or {}
        value = _text(id_obj)
        if str(attrs.get("IdType", "")).lower() == "doi" or value.startswith("10."):
            doi = value
            break
    if not doi:
        for eloc in art.get("ELocationID") or []:
            attrs = getattr(eloc, "attributes", None) or {}
            if str(attrs.get("EIdType", "")).lower() == "doi":
                doi = _text(eloc)
                break
    return {
        "title": title,
        "publication_type": _publication_type(art),
        "url": f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/" if pmid else "",
        "abstract": abstract,
        "citations": "",
        "author_name": ", ".join(authors),
        "summary": abstract[:1500] if abstract else title,
        "is_relevant": True,
        "id": pmid,
        "doi": doi,
        "date": _pub_date(journal, art),
        "journal": _text(journal.get("Title")) if isinstance(journal, dict) else "",
    }


def split_fast_organize(raw_articles: List[Any]) -> Tuple[List[Dict[str, Any]], List[Any]]:
    """Return (mapped_without_llm, still_needs_llm_organize)."""
    mapped, unmapped = [], []
    for article in raw_articles:
        if looks_like_pubmed(article):
            try:
                record = fast_organize_pubmed(article)
            except Exception:
                record = None
            if record and (record["title"] or record["abstract"]):
                mapped.append(record)
                continue
        unmapped.append(article)
    return mapped, unmapped

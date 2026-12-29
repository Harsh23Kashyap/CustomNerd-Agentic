"""Export answer citations as BibTeX or RIS.

Answers carry their sources in ``citations_obj`` (the article dicts built
by ``print_referenced_articles``: title, author_name, journal, date, doi,
url, abstract, id), but there was no way to get them into a reference
manager. This module converts those dicts to BibTeX (``.bib``) or RIS
(``.ris``), deduplicating by DOI, then PMID/id, then normalised title,
and is usable three ways:

- ``POST /export_citations`` in main.py (download from the UI/API),
- as a library: ``articles_to_bibtex(articles)`` / ``articles_to_ris(...)``,
- as a CLI over a saved JSON payload:
  ``python citation_export.py citations.json --format ris -o refs.ris``
  where the JSON is a list of articles or an object with a
  ``citations_obj`` / ``articles`` / ``items`` list.

Standard library only, so it is unit-testable without the backend stack.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import unicodedata

# Whole-field missing-value markers. ``replace_invalid_values`` stamps
# "Not Detected" into any absent field, so it can arrive in title, authors,
# journal, date, doi, url, abstract or id; such fields are omitted from the
# export, never exported literally. Only a whole-field marker is dropped, so
# real text merely containing the phrase (an abstract, say) survives.
_MISSING_VALUES = {"", "not found", "not detected", "none", "null"}


def _clean(value) -> str:
    if value is None:
        return ""
    text = re.sub(r"\s+", " ", str(value)).strip()
    marker = text.strip(" .;:[]()").lower()
    return "" if marker in _MISSING_VALUES else text


_NAME_SUFFIXES = {"jr", "jr.", "sr", "sr.", "ii", "iii", "iv", "phd", "md"}


def _is_surname_part(part: str) -> bool:
    tokens = [t for t in part.split() if t.lower() not in _NAME_SUFFIXES]
    return len(tokens) == 1


def _split_author_chunk(chunk: str) -> list:
    parts = [p for p in (_clean(p) for p in chunk.split(",")) if p]
    if len(parts) <= 1:
        return parts
    # "Surname, Given" pairs stay one author each: "Smith, Jane, Doe, John"
    # or "Smith, Jane Marie, Doe, John Paul". A comma-separated string of
    # full names (how _flatten_authors joins the author list into
    # author_name: "Jane Smith, John Doe") has a multi-word first part, so
    # each comma-separated part is its own author.
    if len(parts) % 2 == 0 and all(_is_surname_part(p) for p in parts[::2]):
        return [f"{parts[i]}, {parts[i + 1]}"
                for i in range(0, len(parts), 2)]
    return parts


def _split_authors(raw) -> list:
    names = []
    for chunk in re.split(r";|\s+and\s+", str(raw)):
        names.extend(_split_author_chunk(chunk))
    return names


def _authors(article: dict) -> list:
    for key in ("authors", "author_name", "author"):
        raw = article.get(key)
        if not raw:
            continue
        if isinstance(raw, dict):
            raw = [raw]
        if not isinstance(raw, list):
            names = _split_authors(raw)
        else:
            names = []
            for item in raw:
                if isinstance(item, dict):
                    name = next((_clean(item.get(k)) for k in
                                 ("name", "full_name", "fullname", "author")
                                 if _clean(item.get(k))), "")
                    if not name and (item.get("family") or item.get("given")):
                        name = ", ".join(
                            filter(None, [_clean(item.get("family")),
                                          _clean(item.get("given"))]))
                else:
                    name = item
                if name:
                    names.extend(_split_authors(name))
        if names:
            return names
    return []


def _doi(article: dict) -> str:
    doi = _clean(article.get("doi"))
    doi = re.sub(r"^(https?://(dx\.)?doi\.org/|doi:\s*)", "", doi, flags=re.I)
    return doi.rstrip(".,);").lower()


def _year(article: dict) -> str:
    for key in ("year", "date", "published", "publication_date"):
        match = re.search(r"\b(1[5-9]\d\d|20\d\d)\b", _clean(article.get(key)))
        if match:
            return match.group(1)
    return ""


def _normalise(article) -> dict | None:
    if not isinstance(article, dict):
        return None
    title = _clean(article.get("title"))
    doi = _doi(article)
    if not title and not doi:
        return None
    return {
        "title": title,
        "authors": _authors(article),
        "journal": _clean(article.get("journal")) or _clean(article.get("source")),
        "year": _year(article),
        "doi": doi,
        "url": _clean(article.get("url")),
        "abstract": _clean(article.get("abstract")),
        "id": (_clean(article.get("id")) or _clean(article.get("PMID"))
               or _clean(article.get("pmid"))),
    }


def _dedupe(articles) -> list:
    seen, out = set(), []
    for raw in articles or []:
        article = _normalise(raw)
        if article is None:
            continue
        key = (("doi", article["doi"]) if article["doi"] else
               ("id", article["id"]) if article["id"] else
               ("title", re.sub(r"[^a-z0-9]", "", article["title"].lower())))
        if key in seen:
            continue
        seen.add(key)
        out.append(article)
    return out


def _ascii_word(text: str) -> str:
    folded = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z]", "", folded.lower())


def _citekeys(articles: list) -> list:
    used, keys = set(), []
    for article in articles:
        surname = ""
        if article["authors"]:
            first = article["authors"][0]
            surname = _ascii_word(first.split(",")[0].split()[-1] if first else "")
        title_word = next((_ascii_word(w) for w in article["title"].split()
                           if len(_ascii_word(w)) > 2), "ref")
        base = f"{surname or 'anon'}{article['year']}{title_word}"
        key, suffix = base, ord("b")
        while key in used:
            key = base + chr(suffix)
            suffix += 1
        used.add(key)
        keys.append(key)
    return keys


def _bibtex_escape(text: str) -> str:
    for char in ("\\", "&", "%", "$", "#", "_", "{", "}", "~", "^"):
        text = text.replace(char, "\\" + char) if char != "\\" else text
    return text


def articles_to_bibtex(articles) -> str:
    """BibTeX ``@article`` entries for citation article dicts."""
    entries = []
    deduped = _dedupe(articles)
    for article, key in zip(deduped, _citekeys(deduped)):
        fields = [
            ("title", article["title"]),
            ("author", " and ".join(article["authors"])),
            ("journal", article["journal"]),
            ("year", article["year"]),
            ("doi", article["doi"]),
            ("url", article["url"]),
            ("abstract", article["abstract"]),
            ("note", f"PMID: {article['id']}" if article["id"] else ""),
        ]
        lines = [f"  {name} = {{{_bibtex_escape(value)}}}"
                 for name, value in fields if value]
        entries.append("@article{" + key + ",\n" + ",\n".join(lines) + "\n}")
    return "\n\n".join(entries) + ("\n" if entries else "")


def articles_to_ris(articles) -> str:
    """RIS records (``TY  - JOUR`` ...) for citation article dicts."""
    records = []
    for article in _dedupe(articles):
        lines = ["TY  - JOUR"]
        if article["title"]:
            lines.append(f"TI  - {article['title']}")
        lines += [f"AU  - {name}" for name in article["authors"]]
        for tag, value in (("JO", article["journal"]), ("PY", article["year"]),
                           ("DO", article["doi"]), ("UR", article["url"]),
                           ("AB", article["abstract"]),
                           ("AN", article["id"])):
            if value:
                lines.append(f"{tag}  - {value}")
        lines.append("ER  -")
        records.append("\n".join(lines))
    return "\n\n".join(records) + ("\n" if records else "")


def export_citations(articles, fmt: str) -> str:
    fmt = (fmt or "bibtex").strip().lower()
    if fmt in ("bibtex", "bib"):
        return articles_to_bibtex(articles)
    if fmt == "ris":
        return articles_to_ris(articles)
    raise ValueError(f"unsupported citation format: {fmt!r} (use bibtex or ris)")


def _articles_from_payload(payload) -> list:
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        for key in ("citations_obj", "articles", "items", "citations"):
            if isinstance(payload.get(key), list):
                return payload[key]
    raise ValueError("expected a JSON list of articles or an object with "
                     "a citations_obj/articles/items list")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="Export CustomNerd citations as BibTeX or RIS.")
    parser.add_argument("input", help="JSON file of articles / citations_obj, or - for stdin")
    parser.add_argument("--format", choices=("bibtex", "bib", "ris"), default="bibtex")
    parser.add_argument("-o", "--output", help="write here instead of stdout")
    args = parser.parse_args(argv)
    raw = sys.stdin.read() if args.input == "-" else open(args.input, encoding="utf-8").read()
    text = export_citations(_articles_from_payload(json.loads(raw)), args.format)
    if args.output:
        with open(args.output, "w", encoding="utf-8") as handle:
            handle.write(text)
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

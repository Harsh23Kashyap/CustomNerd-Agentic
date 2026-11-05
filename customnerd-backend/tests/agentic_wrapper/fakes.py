"""Test doubles: FakeTools records every step and counts 'LLM calls' the way
the real backend functions would make them."""

from __future__ import annotations

from typing import Any, Dict, List, Optional


def pubmed_record(pmid: str, title: str, abstract: str, pub_types=("Journal Article",)) -> Dict[str, Any]:
    return {
        "MedlineCitation": {
            "PMID": pmid,
            "Article": {
                "ArticleTitle": title,
                "Abstract": {"AbstractText": [abstract]},
                "Journal": {"Title": "Journal of Tests", "JournalIssue": {"PubDate": {"Year": "2020", "Month": "Jan"}}},
                "AuthorList": [{"LastName": "Doe", "Initials": "J"}],
                "PublicationTypeList": list(pub_types),
            },
        },
        "PubmedData": {"ArticleIdList": [f"10.1000/{pmid}"]},
    }


LONG = "Folic acid supplementation and memory in older adults were studied in a randomized trial. " * 4


class FakeTools:
    def __init__(self, *, batches=None, queries=None, relevant_ids=None, answer="An answer.\n\nReferences:\n1. x",
                 query_error: Optional[BaseException] = None, answer_error: Optional[BaseException] = None,
                 answers: Optional[List[str]] = None, url_text: str = ""):
        # batches: list of article lists returned by successive retrieve() calls
        self.batches = list(batches if batches is not None else [[pubmed_record(str(i), f"Folic acid memory {i}", LONG) for i in range(5)]])
        self.queries = queries if queries is not None else ["folic acid memory", "Query: x"]
        self.relevant_ids = relevant_ids  # None => all relevant
        self.answer_text = answer
        self.answers = list(answers) if answers else None
        self.query_error = query_error
        self.answer_error = answer_error
        self.url_text = url_text
        self.calls: List[str] = []
        self.llm_calls = 0
        self.tokens = 0
        self.messages: List[str] = []

    def usage(self):
        return {"llm_calls": self.llm_calls, "total_tokens": self.tokens}

    def _llm(self, n=1, tokens=100):
        self.llm_calls += n
        self.tokens += n * tokens

    def progress(self, m):
        self.messages.append(m)

    def generate_queries(self, q):
        self.calls.append("generate_queries")
        self._llm(2)
        if self.query_error:
            raise self.query_error
        return self.queries

    def backup_queries(self, q):
        self.calls.append("backup_queries")
        return [w for w in q.lower().replace("?", "").split() if len(w) > 3][:3] or []

    def retrieve(self, queries, first):
        self.calls.append(f"retrieve:{len(queries)}")
        batch = self.batches.pop(0) if self.batches else []
        return {"articles": batch, "retrieval_confidence": None, "id_articles": []}

    def fast_organize(self, raw):
        from agentic.organize import split_fast_organize
        self.calls.append("fast_organize")
        return split_fast_organize(raw)

    def organize_all(self, raw, q):
        self.calls.append(f"organize_all:{len(raw)}")
        self._llm(2 * len(raw))
        from agentic.organize import fast_organize_pubmed, looks_like_pubmed
        return [fast_organize_pubmed(a) if looks_like_pubmed(a) else {"title": str(a), "abstract": "", "url": "", "id": str(a)} for a in raw]

    organize_unmapped = organize_all

    def process_documents(self):
        self.calls.append("process_documents")
        return []

    def url_enrich(self, arts):
        self.calls.append(f"url_enrich:{len(arts)}")
        self._llm(len(arts))
        return arts

    def url_enrich_selected(self, arts, mode, min_abstract, max_calls):
        self.calls.append(f"url_enrich_selected:{mode}")
        n = 0
        for a in arts:
            if (mode == "always" or len(a.get("abstract") or "") < min_abstract) and self.url_text and n < max_calls:
                n += 1
        self._llm(n)
        return arts, {"why": "fake", "enriched": n, "skipped": len(arts) - n}

    def classify(self, arts, q):
        self.calls.append(f"classify:{len(arts)}")
        self._llm(len(arts))
        if self.relevant_ids is None:
            return list(arts), []
        rel = [a for a in arts if a.get("id") in self.relevant_ids]
        return rel, [a for a in arts if a not in rel]

    def trim(self, items, q):
        self.calls.append("trim")
        return items

    def answer(self, items, q, conf):
        self.calls.append(f"answer:{len(items)}:{conf}")
        self._llm(1, tokens=1000)
        if self.answer_error:
            raise self.answer_error
        if self.answers:
            return self.answers.pop(0)
        return self.answer_text

    def answer_is_empty(self, answer):
        return (answer or "").strip() in ("", "None")

    def cite(self, answer, items):
        self.calls.append("cite")
        return [{"title": i.get("title")} for i in items]

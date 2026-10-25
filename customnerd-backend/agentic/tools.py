"""Adapters from the controller's Tools interface to the existing backend
functions (main.py / helper_functions.py). `host` is the main module, so
whatever user_search_apis the active nerd state loaded is what gets used.
Prompts, parsing and per-call behaviour are the original code.
"""

from __future__ import annotations

import json
import logging
import os
import re
from typing import Any, Dict, List, Optional

from .organize import split_fast_organize

_SAFE_URL = re.compile(r"^https?://[A-Za-z0-9.\-]+(:\d+)?(/[A-Za-z0-9._~:/?#\[\]@!$&'()*+,;=%\-]*)?$")


def _frontend_flag(host, *path: str) -> bool:
    try:
        with open('../customnerd-website/user_env.js', 'r', encoding='utf-8') as fh:
            content = fh.read()
        start, end = content.find('{'), content.rfind('}') + 1
        if start == -1 or end == 0:
            return False
        node: Any = host.json5.loads(content[start:end])
        for key in path:
            node = node.get(key, {}) if isinstance(node, dict) else {}
        return bool(node) if not isinstance(node, dict) else False
    except Exception as exc:
        logging.info(f"[agentic] frontend config not read ({exc}); {'.'.join(path)} off")
        return False


class BackendTools:
    def __init__(self, host, *, unique_id: str, question: str, search_db: bool, search_id: bool,
                 id_list: List[str], search_doc: bool, file_metadata_list: List[dict]):
        self.host = host
        self.question = question
        self.uid = unique_id
        self.search_db = bool(search_db)
        self.search_id = bool(search_id)
        self.id_list = list(id_list or [])
        self.search_doc = bool(search_doc)
        self.files = file_metadata_list or []

    def _scope(self, stage: str):
        return self.host.lifecycle_scope(stage, request_id=self.uid)

    def progress(self, message: str) -> None:
        self.host.sync_send_update(self.uid, message)

    # ------------------------------------------------------------ queries
    def generate_queries(self, question: str) -> List[str]:
        with self._scope("Query Generation"):
            _, _, query_list = self.host.query_generation(question)
        if _frontend_flag(self.host, 'USER_FLOW', 'query_cleaning', 'visible'):
            path = os.path.join(os.path.dirname(os.path.abspath(self.host.__file__)), 'clean_query.py')
            if os.path.exists(path):
                try:
                    import clean_query
                    with self._scope("Query Cleaning"):
                        query_list = clean_query.clean_query(query_list)
                except Exception as exc:
                    logging.warning(f"[agentic] clean_query failed ({exc}); using original queries")
        return query_list

    def backup_queries(self, question: str) -> List[str]:
        return self.host.deterministic_backup_queries(question)

    # ---------------------------------------------------------- retrieval
    def retrieve(self, queries: List[str], first_attempt: bool) -> Dict[str, Any]:
        host = self.host
        articles: List[Any] = []
        confidence = None
        id_articles: List[Any] = []
        with self._scope("Retrieval"):
            if self.search_db and queries:
                collect = getattr(host, 'collect_articles', None)
                if not callable(collect):
                    module = host.missing_modules.get('user_search_apis', {}).get('module_name', 'unknown')
                    self.progress(f"ERROR: Error: collect_articles function is not available. Missing module: "
                                  f"{module}. Please check /check_missing_modules for details.")
                else:
                    try:
                        if first_attempt and host.is_cascade_mode():
                            host.set_retrieval_mode("cascade", request_id=self.uid)
                            articles, meta = host.tiered_collect_articles(
                                lambda ql: host.collect_articles_with_curl_fallback(collect, ql), self.question, queries)
                            if meta.get("error"):
                                self.progress("Tiered search unavailable; using standard article search...")
                                articles = host.collect_articles_with_curl_fallback(collect, queries)
                            else:
                                confidence = meta.get("retrieval_confidence")
                        else:
                            if first_attempt:
                                host.set_retrieval_mode("strict", request_id=self.uid)
                            articles = host.collect_articles_with_curl_fallback(collect, queries)
                    except Exception as exc:
                        logging.error(f"Error collecting articles: {exc}")
                        self.progress(f"ERROR: Error collecting articles: {exc}")
                        articles = []
            articles = list(articles or [])
            if first_attempt and self.search_id and self.id_list:
                if articles:
                    try:
                        articles = [a for a in articles
                                    if a.get('MedlineCitation', {}).get('PMID') not in self.id_list]
                    except (KeyError, AttributeError):
                        pass
                self.progress("Fetching articles by user passed IDs...")
                fetch = getattr(host, 'fetch_articles_by_ids', None) or getattr(host, 'fetch_articles_by_pmids', None)
                try:
                    if not callable(fetch):
                        raise NameError("fetch_articles_by_ids function is not available")
                    id_articles = host.run_with_rate_limit_curl_fallback(fetch, list(self.id_list)) or []
                    self.progress(f"Fetched {len(id_articles)} articles by user passed IDs...")
                except Exception as exc:
                    self.progress(f"ERROR: Error fetching articles by IDs: {exc}")
                    id_articles = []
        return {"articles": articles, "retrieval_confidence": confidence, "id_articles": id_articles}

    # ----------------------------------------------------------- organize
    def fast_organize(self, raw: List[Any]):
        return split_fast_organize(raw)

    def organize_all(self, raw: List[Any], question: str) -> List[Dict[str, Any]]:
        self.progress("Analyzing article content and extracting key insights...")
        with self._scope("Retrieval"):
            out = self.host.concurrent_organize_database_articles(raw, question, self.uid)
        self.progress("Looking into the articles in depth...")
        return out

    organize_unmapped = organize_all

    def process_documents(self) -> List[Dict[str, Any]]:
        with self._scope("Retrieval"):
            return self.host.process_pdf_articles_parallel(self.files, self.uid)

    # ------------------------------------------------------------- enrich
    def url_enrich(self, articles: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        with self._scope("Retrieval"):
            return self.host.process_articles_by_url(articles)

    def url_enrich_selected(self, articles, mode: str, min_abstract: int, max_calls: int):
        if mode == "never":
            return articles, {"why": "AGENT_URL_ENRICH=never", "enriched": 0, "skipped": len(articles)}
        out, enriched, skipped, empty_text, calls = [], 0, 0, 0, 0
        with self._scope("Retrieval"):
            for art in articles:
                url = str(art.get('url') or '').strip()
                wants = mode == "always" or len(str(art.get('abstract') or '')) < min_abstract
                if not wants or not _SAFE_URL.match(url) or calls >= max_calls:
                    skipped += 1
                    out.append(art)
                    continue
                text = self.host.url_to_summary(url)
                if not (text or "").strip():
                    empty_text += 1
                    skipped += 1
                    out.append(art)
                    continue
                calls += 1
                summary = self.host.generate_summary(text)
                if (summary or "").strip():
                    art = dict(art, summary=summary)
                    enriched += 1
                out.append(art)
        why = (f"enriched {enriched}; skipped {skipped} (abstract already usable, no/unsafe URL, "
               f"budget, or {empty_text} empty page fetches -> no LLM call)")
        return out, {"why": why, "enriched": enriched, "skipped": skipped}

    # ---------------------------------------------------------- relevance
    def classify(self, articles, question: str):
        with self._scope("Reranking"):
            return self.host.concurrent_relevance_classification(articles, question, self.uid)

    def trim(self, items, question: str):
        with self._scope("Reranking"):
            return self.host.trim_relevant_articles_by_token_limit(items, question)

    # ------------------------------------------------------------- answer
    def answer(self, items, question: str, confidence: Optional[str]) -> str:
        with self._scope("Final Answer"):
            return self.host.generate_final_response(items, question, confidence)

    def answer_is_empty(self, answer: Optional[str]) -> bool:
        """True when the model text is empty (the pipeline always appends the disclaimer)."""
        body = str(answer or "")
        disclaimer = str(getattr(self.host, "DISCLAIMER_TEXT", "") or "")
        if disclaimer:
            body = body.replace(disclaimer, "")
        return body.strip() in ("", "None")

    def cite(self, answer: str, items):
        with self._scope("Final Answer"):
            return self.host.print_referenced_articles(answer, items)


def append_history(host, unique_id: str, input_text: str, result_object: Dict[str, Any]) -> None:
    """Same behaviour as the original pipeline's historical_answer.json append."""
    try:
        if not _frontend_flag(host, 'USER_FLOW', 'chat_history', 'visible'):
            return
        path = "historical_answer.json"
        data: list = []
        if os.path.exists(path) and os.path.getsize(path) > 0:
            with open(path, 'r', encoding='utf-8') as fh:
                try:
                    data = json.load(fh)
                    if not isinstance(data, list):
                        data = [data]
                except Exception:
                    data = []
        import time
        data.append({"timestamp": time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
                     "session_id": unique_id, "input_text": input_text, "result": result_object})
        with open(path, 'w', encoding='utf-8') as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
    except Exception as exc:
        print(f"Warning: Could not append to historical_answer.json: {exc}")

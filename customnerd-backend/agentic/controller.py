"""Agentic controller around the existing CustomNerd pipeline calls.

The controller owns *which* step runs next and *when to stop*; the steps
themselves are the original backend functions, reached through a `Tools`
object (see agentic/tools.py), so prompts and parsing are unchanged.

Policies
  LinearPolicy  the original order, no extra decisions (parity mode)
  RulePolicy    proposal shape B: validate input, fall back on bad queries,
                re-search on empty retrieval, organize Entrez records without
                an LLM, enrich from URL only when it can help, cap relevance
                calls to the budget, always keep budget for the answer.

Stopping (all modes): at most `max_steps` actions (a for-loop, so a buggy
policy cannot spin), then the answer is forced; budget caps (LLM calls,
tokens, wall clock) end the gathering phase early; a disconnected client
stops the run before the next step.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Protocol

from .config import AgentConfig
from .errors import AgentStepError, is_fatal_model_error

VALIDATE = "validate"
PLAN = "plan_queries"
RETRIEVE = "retrieve"
RESEARCH = "re_search"
ORGANIZE = "organize"
DOCS = "process_documents"
ENRICH = "url_enrich"
CLASSIFY = "classify_relevance"
ANSWER = "answer"
CITE = "citations"
DONE = "done"

# Calls an organize of one non-PubMed record can take (extract + type [+ abstract]).
ORGANIZE_CALLS_PER_ARTICLE = 3
# Budget always held back for the answer (answer + one retry on an empty answer).
ANSWER_RESERVE_CALLS = 2
FALLBACK_TOP_K = 5
MAX_QUERY_CHARS = 4000  # PubMed boolean queries with MeSH/pt filters are often 300-600 chars
MAX_QUERIES = 8

_STOP = frozenset(
    "a an the is are was were be been being have has had do does did will would can could should may might "
    "must shall to of in for on with at by from as into through during before after above below between out "
    "off over under again how what when where why which who whom this that these those i me my we our you "
    "your they their it its and or not no yes any some there than then so if about".split()
)


class EmptyAnswerError(RuntimeError):
    pass


class AgentCancelled(Exception):
    pass


def key_terms(text: str) -> List[str]:
    return [t for t in re.findall(r"[a-z0-9]+", (text or "").lower()) if len(t) > 2 and t not in _STOP]


def overlap_score(article: Dict[str, Any], terms: List[str]) -> float:
    if not terms:
        return 0.0
    blob = " ".join(str(article.get(k) or "") for k in ("title", "abstract", "summary")).lower()
    return sum(1 for t in set(terms) if t in blob) / len(set(terms))


def clean_queries(raw: Any) -> List[str]:
    """Drop empty, non-string, JSON-looking and over-long queries; dedupe."""
    if isinstance(raw, str):
        raw = [raw]
    if not isinstance(raw, (list, tuple)):
        return []
    out: List[str] = []
    seen = set()
    for q in raw:
        if not isinstance(q, str):
            continue
        q = " ".join(q.split()).strip().strip('"').strip()
        if not q or len(q) > MAX_QUERY_CHARS or q.startswith(("{", "[")) or not re.search(r"[A-Za-z0-9]", q):
            continue
        if q.lower() in seen:
            continue
        seen.add(q.lower())
        out.append(q)
    return out[:MAX_QUERIES]


class Tools(Protocol):
    def generate_queries(self, question: str) -> List[str]: ...
    def backup_queries(self, question: str) -> List[str]: ...
    def retrieve(self, queries: List[str], first_attempt: bool) -> Dict[str, Any]: ...
    def organize_unmapped(self, raw: List[Any], question: str) -> List[Dict[str, Any]]: ...
    def fast_organize(self, raw: List[Any]) -> tuple: ...
    def organize_all(self, raw: List[Any], question: str) -> List[Dict[str, Any]]: ...
    def process_documents(self) -> List[Dict[str, Any]]: ...
    def url_enrich(self, articles: List[Dict[str, Any]]) -> List[Dict[str, Any]]: ...
    def url_enrich_selected(self, articles: List[Dict[str, Any]], mode: str, min_abstract: int,
                            max_calls: int) -> tuple: ...
    def classify(self, articles: List[Dict[str, Any]], question: str) -> tuple: ...
    def trim(self, items: List[Dict[str, Any]], question: str) -> List[Dict[str, Any]]: ...
    def answer(self, items: List[Dict[str, Any]], question: str, confidence: Optional[str]) -> str: ...
    def cite(self, answer: str, items: List[Dict[str, Any]]) -> Any: ...
    def answer_is_empty(self, answer: Optional[str]) -> bool: ...
    def progress(self, message: str) -> None: ...


class Budget:
    """Per-request caps. `usage_fn` returns {"llm_calls": n, "total_tokens": t}."""

    def __init__(self, config: AgentConfig, usage_fn: Callable[[], Optional[Dict[str, int]]],
                 clock: Callable[[], float] = time.monotonic):
        self.config = config
        self._usage_fn = usage_fn
        self._clock = clock
        self._t0 = clock()

    def usage(self) -> Dict[str, int]:
        u = self._usage_fn() or {}
        return {"llm_calls": int(u.get("llm_calls", 0)), "total_tokens": int(u.get("total_tokens", 0))}

    def elapsed(self) -> float:
        return self._clock() - self._t0

    def calls_left_for_gathering(self) -> int:
        return max(0, self.config.max_llm_calls - self.usage()["llm_calls"] - ANSWER_RESERVE_CALLS)

    def exhausted(self) -> Optional[str]:
        u = self.usage()
        if u["llm_calls"] >= self.config.max_llm_calls - ANSWER_RESERVE_CALLS:
            return "llm_call_cap"
        if u["total_tokens"] >= self.config.max_total_tokens:
            return "token_cap"
        if self.elapsed() >= self.config.max_seconds:
            return "time_cap"
        return None


@dataclass
class AgentState:
    question: str
    search_db: bool = True
    search_doc: bool = False
    validated: bool = False
    rejected: bool = False
    queries: List[str] = field(default_factory=list)
    tried_queries: List[str] = field(default_factory=list)
    queries_planned: bool = False
    pending_retrieve: bool = False
    search_attempts: int = 0
    retrieval_confidence: Optional[str] = None
    raw_batch: List[Any] = field(default_factory=list)
    seen_ids: set = field(default_factory=set)
    organized: bool = True          # nothing to organize until a batch arrives
    docs_done: bool = False
    batch: List[Dict[str, Any]] = field(default_factory=list)
    enriched: bool = True
    classified: bool = True
    relevant: List[Dict[str, Any]] = field(default_factory=list)
    irrelevant_count: int = 0
    id_articles: List[Dict[str, Any]] = field(default_factory=list)
    doc_articles: List[Dict[str, Any]] = field(default_factory=list)
    gathering_stopped: Optional[str] = None
    answer: Optional[str] = None
    final_items: List[Dict[str, Any]] = field(default_factory=list)
    citations: Any = None
    steps: int = 0
    decisions: List[Dict[str, Any]] = field(default_factory=list)
    stop_reason: Optional[str] = None

    def note(self, action: str, why: str, **extra: Any) -> None:
        self.decisions.append({"step": self.steps, "action": action, "why": why, **extra})


class LinearPolicy:
    """Original order, one pass, no extra decisions (AGENT_MODE=linear)."""

    name = "linear"

    def next_action(self, s: AgentState, budget: Budget) -> str:
        if s.answer is not None:
            return CITE if s.citations is None else DONE
        if s.search_db and not s.queries_planned:
            return PLAN
        if s.pending_retrieve or (not s.search_db and s.search_attempts == 0):
            return RETRIEVE
        if not s.organized:
            return ORGANIZE
        if s.search_doc and not s.docs_done:
            return DOCS
        if not s.enriched:
            return ENRICH
        if not s.classified:
            return CLASSIFY
        return ANSWER


class RulePolicy:
    """Proposal shape B (RuleController)."""

    name = "rule"

    def next_action(self, s: AgentState, budget: Budget) -> str:
        if not s.validated:
            return VALIDATE
        if s.rejected:
            return DONE
        if s.answer is not None:
            return CITE if s.citations is None else DONE
        if s.gathering_stopped is None:
            reason = budget.exhausted()
            if reason:
                s.gathering_stopped = reason
                s.note(ANSWER, f"budget reached ({reason}); answering with what was gathered", usage=budget.usage())
                return ANSWER
        else:
            return ANSWER
        if s.search_db and not s.queries_planned:
            return PLAN
        if s.pending_retrieve or (not s.search_db and s.search_attempts == 0):
            return RETRIEVE
        if not s.organized:
            return ORGANIZE
        if s.search_doc and not s.docs_done:
            return DOCS
        if not s.enriched:
            return ENRICH
        if not s.classified:
            return CLASSIFY
        if s.search_db and not s.relevant and s.search_attempts < budget.config.max_search_attempts:
            return RESEARCH
        return ANSWER


class Controller:
    def __init__(self, policy, tools: Tools, config: AgentConfig, budget: Budget,
                 is_cancelled: Callable[[], bool] = lambda: False):
        self.policy = policy
        self.tools = tools
        self.config = config
        self.budget = budget
        self.is_cancelled = is_cancelled
        self.rule = policy.name == "rule"
        self._handlers = {
            VALIDATE: self._validate, PLAN: self._plan, RETRIEVE: self._retrieve, RESEARCH: self._research,
            ORGANIZE: self._organize, DOCS: self._docs, ENRICH: self._enrich, CLASSIFY: self._classify,
            ANSWER: self._answer, CITE: self._cite,
        }

    # ------------------------------------------------------------------ run
    def run(self, s: AgentState) -> AgentState:
        for _ in range(self.config.max_steps):
            self._check_cancel(s)
            action = self.policy.next_action(s, self.budget)
            if action == DONE:
                s.stop_reason = s.stop_reason or ("rejected_input" if s.rejected else
                                                  s.gathering_stopped or "answered")
                return s
            self._do(action, s)
        # Step cap reached: force the answer (the one step always reserved).
        s.stop_reason = "max_steps"
        s.note(ANSWER, f"max_steps={self.config.max_steps} reached; forcing the answer")
        if not s.rejected:
            if s.answer is None:
                self._check_cancel(s)
                self._do(ANSWER, s)
            if s.citations is None:
                self._do(CITE, s)
        return s

    def _check_cancel(self, s: AgentState) -> None:
        if self.is_cancelled():
            s.stop_reason = "client_disconnected"
            s.note(DONE, "client disconnected; stopping before the next step")
            raise AgentCancelled()

    def _do(self, action: str, s: AgentState) -> None:
        s.steps += 1
        try:
            self._handlers[action](s)
        except (AgentCancelled, AgentStepError):
            raise
        except Exception as exc:
            raise AgentStepError(action, exc) from exc

    # --------------------------------------------------------------- steps
    def _validate(self, s: AgentState) -> None:
        s.validated = True
        q = " ".join((s.question or "").split())
        if not q or not re.search(r"\w", q):
            s.rejected = True
            s.answer = "Please enter a question so I can search the literature for you."
            s.citations = []
            s.note(VALIDATE, "empty or punctuation-only question; no LLM calls")
            return
        if len(q) > self.config.max_question_chars:
            s.rejected = True
            s.answer = (f"Your question is {len(q)} characters long; please shorten it to under "
                        f"{self.config.max_question_chars} characters.")
            s.citations = []
            s.note(VALIDATE, "question too long; no LLM calls", chars=len(q))
            return
        s.question = q
        s.note(VALIDATE, "ok")

    def _plan(self, s: AgentState) -> None:
        s.queries_planned = True
        self.tools.progress("Generating Search Queries...")
        if not self.rule:
            s.queries = self.tools.generate_queries(s.question)
            s.pending_retrieve = True
            return
        if self.budget.calls_left_for_gathering() < 2:
            s.queries = clean_queries(self.tools.backup_queries(s.question)) or [s.question]
            s.note(PLAN, "budget too small for LLM query generation; deterministic queries", queries=s.queries)
        else:
            try:
                raw = self.tools.generate_queries(s.question)
            except Exception as exc:
                if is_fatal_model_error(exc):
                    raise
                raw = []
                s.note(PLAN, f"query generation failed ({type(exc).__name__}); using fallback queries")
            s.queries = clean_queries(raw)
            if not s.queries:
                s.queries = clean_queries(self.tools.backup_queries(s.question)) or [s.question]
                s.note(PLAN, "LLM queries empty or malformed; deterministic fallback", raw=str(raw)[:200])
            else:
                s.note(PLAN, f"{len(s.queries)} queries")
        s.pending_retrieve = True
        self.tools.progress(f"{len(s.queries)} search queries generated. Collecting articles from Article Database...")

    def _retrieve(self, s: AgentState) -> None:
        first = s.search_attempts == 0
        s.search_attempts += 1
        s.pending_retrieve = False
        queries = s.queries if s.search_db else []
        s.tried_queries.extend(queries)
        out = self.tools.retrieve(queries, first)
        raw = list(out.get("articles") or [])
        if first:
            s.id_articles = list(out.get("id_articles") or [])
            s.retrieval_confidence = out.get("retrieval_confidence")
        if self.rule:
            fresh = []
            for art in raw:
                key = _raw_key(art)
                if key and key in s.seen_ids:
                    continue
                if key:
                    s.seen_ids.add(key)
                fresh.append(art)
            if len(fresh) != len(raw):
                s.note(RETRIEVE, f"dropped {len(raw) - len(fresh)} duplicates from earlier searches")
            raw = fresh
            s.note(RETRIEVE, f"attempt {s.search_attempts}: {len(raw)} new articles", queries=len(queries))
        s.raw_batch = raw
        # an empty batch needs no organize/enrich/classify
        s.organized = s.enriched = s.classified = not raw
        self.tools.progress(f"Collected {len(raw)} articles...")

    def _research(self, s: AgentState) -> None:
        tried = {q.lower() for q in s.tried_queries}
        backups = [q for q in clean_queries(self.tools.backup_queries(s.question)) if q.lower() not in tried]
        if not backups:
            # Nothing new to try: do not loop, answer with low confidence.
            s.search_attempts = self.config.max_search_attempts
            s.note(RESEARCH, "no new backup queries; giving up on re-search")
            return
        s.queries = backups
        s.pending_retrieve = True
        s.note(RESEARCH, "no relevant articles yet; re-searching with deterministic backup queries",
               queries=backups)
        self.tools.progress("No relevant articles found yet; trying broader searches...")

    def _organize(self, s: AgentState) -> None:
        raw, s.raw_batch = s.raw_batch, []
        s.organized = True
        if not self.rule or not self.config.fast_organize:
            s.batch = self.tools.organize_all(raw, s.question)
            return
        mapped, unmapped = self.tools.fast_organize(raw)
        if unmapped:
            cap = self.budget.calls_left_for_gathering() - len(mapped) - len(unmapped)
            allowed = max(0, cap // ORGANIZE_CALLS_PER_ARTICLE)
            if allowed < len(unmapped):
                s.note(ORGANIZE, f"budget allows LLM organize for {allowed}/{len(unmapped)} non-PubMed records")
                unmapped = unmapped[:allowed]
            mapped = mapped + (self.tools.organize_unmapped(unmapped, s.question) if unmapped else [])
        s.batch = mapped
        s.note(ORGANIZE, f"{len(mapped)} organized ({len(raw) - len(unmapped)} via Entrez fields, no LLM)")

    def _docs(self, s: AgentState) -> None:
        s.docs_done = True
        s.doc_articles = list(self.tools.process_documents() or [])

    def _enrich(self, s: AgentState) -> None:
        s.enriched = True
        if not self.rule:
            s.batch = self.tools.url_enrich(s.batch)
            return
        mode = self.config.url_enrich
        # classification of the batch outranks enrichment for the budget
        room = self.budget.calls_left_for_gathering() - len(s.batch)
        if mode != "never" and room <= 0:
            s.note(ENRICH, "skipped: budget is reserved for relevance + answer")
            return
        s.batch, info = self.tools.url_enrich_selected(s.batch, mode, self.config.min_abstract_chars, max_calls=max(0, room))
        s.note(ENRICH, info.get("why", ""), enriched=info.get("enriched", 0), skipped=info.get("skipped", 0))

    def _classify(self, s: AgentState) -> None:
        s.classified = True
        batch, s.batch = s.batch, []
        self.tools.progress("Looking at each article in detail to assess relevance...")
        if not self.rule:
            rel, irr = self.tools.classify(batch, s.question)
            s.relevant.extend(rel)
            s.irrelevant_count += len(irr)
            return
        left = self.budget.calls_left_for_gathering()
        terms = key_terms(s.question)
        if left <= 0:
            top = sorted(batch, key=lambda a: overlap_score(a, terms), reverse=True)[:FALLBACK_TOP_K]
            s.relevant.extend(top)
            s.retrieval_confidence = "low"
            s.note(CLASSIFY, f"no budget for relevance calls; kept top {len(top)} by term overlap")
            return
        if left < len(batch):
            batch = sorted(batch, key=lambda a: overlap_score(a, terms), reverse=True)[:left]
            s.note(CLASSIFY, f"budget caps relevance to the {left} best-overlap articles")
        rel, irr = self.tools.classify(batch, s.question)
        s.relevant.extend(rel)
        s.irrelevant_count += len(irr)
        s.note(CLASSIFY, f"{len(rel)} relevant / {len(irr)} not")

    def _answer(self, s: AgentState) -> None:
        items = list(s.relevant) + list(s.id_articles) + list(s.doc_articles)
        if self.rule and not items and s.retrieval_confidence != "low":
            s.retrieval_confidence = "low"
            s.note(ANSWER, "no relevant articles; answering with low retrieval confidence")
        self.tools.progress("Synthesizing final response...")
        items = self.tools.trim(items, s.question)
        answer = self.tools.answer(items, s.question, s.retrieval_confidence)
        if self.rule and self.tools.answer_is_empty(answer):
            s.note(ANSWER, "empty answer; retrying once")
            answer = self.tools.answer(items, s.question, s.retrieval_confidence)
            if self.tools.answer_is_empty(answer):
                raise EmptyAnswerError("The model returned an empty answer twice")
        s.answer = answer
        s.final_items = items
        self.tools.progress("Generated final response...")

    def _cite(self, s: AgentState) -> None:
        s.citations = self.tools.cite(s.answer or "", s.final_items)


def _raw_key(article: Any) -> Optional[str]:
    if isinstance(article, dict):
        mc = article.get("MedlineCitation")
        if isinstance(mc, dict) and mc.get("PMID"):
            return "pmid:" + str(mc.get("PMID"))
        for k in ("id", "doi", "url", "link"):
            if article.get(k):
                return f"{k}:{article[k]}"
    return None

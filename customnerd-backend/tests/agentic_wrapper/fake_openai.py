"""A tiny OpenAI-compatible /v1/chat/completions server for tests.

Each request is classified by its system prompt (query / contention /
organize / relevance / summary / final). `behaviors[kind]` picks the reply:
  "ok"                      a plausible reply
  ("status", code)          an OpenAI-style error with that HTTP status
  ("sleep", seconds)        sleep, then reply ok (for client timeouts)
  ("content", text|None)    reply ok with exactly this content
  "garbage"                 HTTP 200 with a non-JSON body
  ("reject_param", name)    400 unsupported_value for that sampling param
                            unless it is absent or equal to the default
"""

from __future__ import annotations

import json
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import openai_prompts as P


def _kind(messages) -> str:
    system = next((m.get("content") or "" for m in messages if m.get("role") == "system"), "")
    pairs = [
        ("general_query", P.GENERAL_QUERY_PROMPT), ("contention", P.QUERY_CONTENTION_PROMPT),
        ("relevance", P.RELEVANCE_CLASSIFIER_PROMPT), ("final", P.FINAL_RESPONSE_PROMPT),
    ]
    for name, prompt in pairs:
        if system.strip()[:400] == prompt.strip()[:400]:
            return name
    if "strict JSON extractor" in system:
        return "organize_extract"
    if "Classify the text as either 'review' or 'study'" in system:
        return "organize_type"
    if "Extract the abstract" in system:
        return "organize_abstract"
    if "comprehensive and highly descriptive review" in system:
        return "summary"
    return "other"


def _ok_content(kind: str, messages) -> str:
    user = next((m.get("content") or "" for m in messages if m.get("role") == "user"), "")
    if kind == "general_query":
        return "folic acid AND memory"
    if kind == "contention":
        return "Query: folic acid cognition\nQuery: folate dementia risk\nQuery: B vitamins memory\nQuery: folic acid elderly"
    if kind == "organize_extract":
        pmid = (re.findall(r'"PMID":\s*"(\w+)"', user) or ["0"])[0]
        return json.dumps({"title": f"Organized {pmid}", "authors": ["Doe J"], "abstract": "Folic acid memory " * 5,
                           "journal": "J", "id": pmid, "doi": None, "url": f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/", "date": "2020"})
    if kind == "organize_type":
        return "study"
    if kind == "relevance":
        return "yes"
    if kind == "summary":
        return "A summary of the page."
    if kind == "final":
        tags = sorted(set(re.findall(r"zq\d+", user.split("User Question:")[-1])))
        return "Answer " + " ".join(tags) + "\n\nReferences:\n1. Organized 1"
    return "ok"


class FakeOpenAI:
    def __init__(self):
        self.behaviors: dict = {}
        self.requests: list = []
        self.lock = threading.Lock()
        server = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        server.daemon_threads = True
        self.server = server
        self.port = server.server_address[1]
        self.thread = threading.Thread(target=server.serve_forever, daemon=True)
        self.thread.start()

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}/v1"

    def reset(self, **behaviors):
        with self.lock:
            self.behaviors = dict(behaviors)
            self.requests = []

    def kinds(self):
        with self.lock:
            return [r["kind"] for r in self.requests]

    def count(self, kind=None):
        k = self.kinds()
        return len(k) if kind is None else k.count(kind)

    def close(self):
        self.server.shutdown()
        self.server.server_close()

    def _handler(self):
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, status, payload, raw=False):
                body = payload if raw else json.dumps(payload).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                try:
                    self.wfile.write(body)
                except Exception:
                    pass

            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length) or b"{}")
                messages = body.get("messages") or []
                kind = _kind(messages)
                with fake.lock:
                    fake.requests.append({"kind": kind, "model": body.get("model"), "body": body, "t": time.time()})
                    behavior = fake.behaviors.get(kind, fake.behaviors.get("*", "ok"))
                content = None
                if isinstance(behavior, tuple) and behavior[0] == "status":
                    code = behavior[1]
                    err = {"message": f"fake error {code}", "type": "invalid_request_error",
                           "param": None, "code": {404: "model_not_found", 429: "rate_limit_exceeded"}.get(code)}
                    return self._send(code, {"error": err})
                if isinstance(behavior, tuple) and behavior[0] == "reject_param":
                    param = behavior[1]
                    if param in body and body[param] != 1:
                        return self._send(400, {"error": {"message": f"Unsupported value: '{param}'", "type": "invalid_request_error",
                                                          "param": param, "code": "unsupported_value"}})
                if isinstance(behavior, tuple) and behavior[0] == "reject_param_any" and behavior[1] in body:
                    return self._send(400, {"error": {"message": f"Unsupported parameter: '{behavior[1]}'",
                                                      "type": "invalid_request_error", "param": behavior[1],
                                                      "code": "unsupported_parameter"}})
                if isinstance(behavior, tuple) and behavior[0] == "sleep":
                    time.sleep(behavior[1])
                if behavior == "garbage":
                    return self._send(200, b"<html>not json</html>", raw=True)
                if isinstance(behavior, tuple) and behavior[0] == "content":
                    content = behavior[1]
                else:
                    content = _ok_content(kind, messages)
                prompt_tokens = sum(len(str(m.get("content") or "")) for m in messages) // 4
                completion_tokens = len(content or "") // 4 + 1
                return self._send(200, {
                    "id": "chatcmpl-fake", "object": "chat.completion", "created": int(time.time()),
                    "model": body.get("model"),
                    "choices": [{"index": 0, "finish_reason": "stop",
                                 "message": {"role": "assistant", "content": content}}],
                    "usage": {"prompt_tokens": prompt_tokens, "completion_tokens": completion_tokens,
                              "total_tokens": prompt_tokens + completion_tokens},
                })

        return Handler

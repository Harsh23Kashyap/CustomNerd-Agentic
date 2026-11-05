"""Slice-1 smoke: one question, one mode (off|rule|linear), real backend; logs a summary (no keys).

This is the script behind the single-question numbers in the PR (folic acid
and memory: original flow 262 s / 206 LLM calls / ~530k tokens vs rule mode
81 s / 42 calls / ~42k tokens, on 26 Oct). Those runs predate the disconnect
and empty-question fixes: they are pre-fix numbers until a fresh old-vs-new
run replaces them. It is a client only: it POSTs one question with
benchmark_mode=true and the given agent_mode to an already running backend,
reads the SSE stream to the end, and writes the summary + every event to OUT.

    python benchmarking/smoke_agentic.py BASE_URL MODE "QUESTION" OUT.json

    BASE_URL  backend root, e.g. http://127.0.0.1:8000
    MODE      off (original flow) | rule (shipped wrapper) | linear
    QUESTION  the question text, quoted
    OUT.json  output file (summary: seconds, llm_calls_count, tokens, cost,
              citations, answer, agent decisions; events: the raw SSE stream)

`seconds` is client wall clock from the POST to the final event; the token and
call counts come from the backend's benchmark telemetry. Real model and
PubMed calls: this spends money. Run one mode at a time against an idle server.
"""
import json, sys, time, requests
base, mode, q, out = sys.argv[1:5]
t0 = time.time()
r = requests.post(f"{base}/process_detailed_combined_query", data={
    "user_query": q, "search_pubmed": "true", "search_pmid": "false", "pmids": "[]",
    "search_pdf": "false", "benchmark_mode": "true", "agent_mode": mode}, timeout=60)
print("POST", r.status_code, flush=True)
sid = r.json().get("session_id")
events, final, error = [], None, None
with requests.get(f"{base}/sse", params={"session_id": sid}, stream=True, timeout=(10, 1500)) as s:
    for line in s.iter_lines(decode_unicode=True):
        if not line or not line.startswith("data:"):
            continue
        try:
            d = json.loads(line[5:].strip())
        except Exception:
            continue
        events.append(d)
        if "error" in d:
            error = d["error"]; break
        u = d.get("update")
        if isinstance(u, dict) and "end_output" in u:
            final = u; break
        if isinstance(u, str):
            print(f"[{time.time()-t0:6.1f}s] {u[:160]}", flush=True)
secs = round(time.time() - t0, 1)
summary = {"mode": mode, "seconds": secs, "error": error}
if final:
    for k in ("llm_calls_count", "input_tokens", "output_tokens", "total_tokens", "estimated_cost_usd",
              "runtime_seconds", "model", "llm_model"):
        if k in final: summary[k] = final[k]
    summary["citations"] = [c.get("id") or c.get("pmid") for c in (final.get("citations_obj") or [])]
    summary["answer"] = final.get("end_output")
    summary["agent"] = final.get("agent")
    summary["final_keys"] = sorted(final.keys())
json.dump({"summary": summary, "events": events}, open(out, "w", encoding="utf-8"), indent=1, default=str)
print(json.dumps({k: v for k, v in summary.items() if k not in ("answer", "agent")}, default=str))
print("ANSWER_HEAD:", (summary.get("answer") or "")[:600].replace("\n", " "))

"""Agentic wrapper for the CustomNerd question pipeline.

AGENT_MODE (env) or the `agent_mode` form field selects:
  off     original process_detailed_combined_logic, untouched (default)
  linear  controller with the original step order (parity / plumbing check)
  rule    RuleController (proposal shape B)
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from .config import AgentConfig, resolve_agent_mode
from .controller import AgentCancelled, AgentState, Budget, Controller, LinearPolicy, RulePolicy
from .tools import BackendTools, append_history

__all__ = ["resolve_agent_mode", "run_agentic_query", "AgentConfig"]


def run_agentic_query(*, host, mode: str, input_text: str, search_db: bool, search_id: bool,
                      id_list: List[str], search_doc: bool, file_metadata_list: List[dict],
                      unique_id: str, question_id: Optional[str] = None,
                      benchmark_mode: bool = False) -> Optional[Dict[str, Any]]:
    from benchmarking.telemetry import RequestCancelled, get_request_usage

    config = AgentConfig.from_env()
    # Telemetry always runs in agentic mode: the budget caps read it.
    host.begin_request(unique_id, question_id=question_id, retrieval_mode=None)
    host.set_request_context(unique_id)
    host.add_stage_runtime("Question Start", 0.0, request_id=unique_id)
    host.sync_send_update(unique_id, "Creating a procedure...")

    tools = BackendTools(host, unique_id=unique_id, question=input_text, search_db=search_db,
                         search_id=search_id, id_list=id_list, search_doc=search_doc,
                         file_metadata_list=file_metadata_list)
    policy = RulePolicy() if mode == "rule" else LinearPolicy()
    budget = Budget(config, lambda: get_request_usage(unique_id))
    state = AgentState(question=input_text or "", search_db=bool(search_db), search_doc=bool(search_doc))
    controller = Controller(policy, tools, config, budget,
                            is_cancelled=lambda: host.is_session_disconnected(unique_id))
    try:
        controller.run(state)
    except (AgentCancelled, RequestCancelled):
        # AgentCancelled: disconnect seen between steps. RequestCancelled: seen
        # by the model-call guard inside a step (stops queued parallel calls).
        telemetry = host.finalize_request(unique_id)
        logging.info(f"[agentic] session {unique_id} cancelled after {state.steps} steps, "
                     f"{len(telemetry.get('llm_calls', []))} LLM calls")
        return None

    try:
        result_object = {"end_output": state.answer,
                         "citations_obj": host.replace_invalid_values(state.citations)}
    except Exception as exc:
        print(f"Error in result_object creation: {exc}")
        result_object = {"end_output": state.answer, "citations_obj": ["Not Found"]}

    host.add_stage_runtime("Question End", 0.0, request_id=unique_id)
    telemetry = host.finalize_request(unique_id)
    if benchmark_mode:
        result_object.update(telemetry)
        result_object["duration_seconds"] = telemetry.get("runtime_seconds", 0.0)
        result_object["llm_prompt_tokens"] = telemetry.get("input_tokens", 0)
        result_object["llm_completion_tokens"] = telemetry.get("output_tokens", 0)
        result_object["llm_total_tokens"] = telemetry.get("total_tokens", 0)
        result_object["llm_cost_usd_estimate"] = telemetry.get("estimated_cost_usd", 0.0)
        result_object["llm_calls_count"] = len(telemetry.get("llm_calls", []))
    result_object["agent"] = {
        "mode": mode,
        "stop_reason": state.stop_reason,
        "steps": state.steps,
        "search_attempts": state.search_attempts,
        "relevant_articles": len(state.relevant),
        "retrieval_confidence": state.retrieval_confidence,
        "llm_calls": len(telemetry.get("llm_calls", [])),
        "total_tokens": telemetry.get("total_tokens", 0),
        "runtime_seconds": telemetry.get("runtime_seconds", 0.0),
        "decisions": state.decisions,
        "limits": config.as_dict(),
    }
    host.sync_send_update(unique_id, result_object)
    if not state.rejected:
        append_history(host, unique_id, input_text, result_object)
    return result_object

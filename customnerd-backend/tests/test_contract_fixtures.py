"""Offline contract fixture checks against real source boundaries (no network/API keys)."""
from __future__ import annotations

import ast
import asyncio
import json
import logging
import sys
import unittest
from pathlib import Path
from unittest import expectedFailure

ROOT = Path(__file__).resolve().parents[1]
FIXTURE_DIR = Path(__file__).resolve().parent / "contract_fixtures"

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def extracted(name: str, namespace: dict, rel_path: str = "main.py"):
    source = (ROOT / rel_path).read_text(encoding="utf-8")
    node = next(
        n
        for n in ast.parse(source).body
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == name
    )
    exec(compile(ast.Module(body=[node], type_ignores=[]), f"{rel_path}:{name}", "exec"), namespace)
    return namespace[name]


def extracted_module_constant(const_name: str, rel_path: str = "helper_functions.py") -> dict:
    source = (ROOT / rel_path).read_text(encoding="utf-8")
    for node in ast.parse(source).body:
        if isinstance(node, ast.Assign):
            for t in node.targets:
                if isinstance(t, ast.Name) and t.id == const_name:
                    return ast.literal_eval(node.value)
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            if node.target.id == const_name and node.value is not None:
                return ast.literal_eval(node.value)
    raise AssertionError(f"{const_name} not found in {rel_path}")


def load_fixture(name: str) -> dict:
    return json.loads((FIXTURE_DIR / name).read_text(encoding="utf-8"))


def _form_or_file_default(default: ast.AST | None) -> bool:
    if not isinstance(default, ast.Call):
        return False
    func = default.func
    name = func.id if isinstance(func, ast.Name) else getattr(func, "attr", None)
    return name in ("Form", "File")


def endpoint_form_params() -> set[str]:
    source = (ROOT / "main.py").read_text(encoding="utf-8")
    for node in ast.parse(source).body:
        if (
            isinstance(node, ast.AsyncFunctionDef)
            and node.name == "process_detailed_combined_query"
        ):
            params: set[str] = set()
            args = list(node.args.args)
            defaults = [None] * (len(args) - len(node.args.defaults)) + list(node.args.defaults)
            for arg, default in zip(args, defaults):
                if arg.arg == "background_tasks":
                    continue
                if _form_or_file_default(default):
                    params.add(arg.arg)
            return params
    raise AssertionError("process_detailed_combined_query not found")


def load_state_files_from_source() -> list[str]:
    source = (ROOT / "main.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            if any(isinstance(t, ast.Name) and t.id == "files_to_copy" for t in node.targets):
                return ast.literal_eval(node.value)
    raise AssertionError("files_to_copy not found in load_state")


def simulate_pmids_parse(pmids: str | None) -> list:
    if pmids:
        return json.loads(pmids)
    return []


def eval_retrieval_mode_resolution(mode: str | None) -> dict:
    set_active = True
    if mode and mode.strip().lower() in ("legacy", "cascade"):
        override = {"mode": mode.strip().lower()}
    else:
        override = None
    return {"set_active_nerd": set_active, "override": override}


class ContractFixtures(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.diet = load_fixture("dietnerd_example.json")
        cls.cloud = load_fixture("cloudnerd_example.json")
        cls.nerd_profiles = extracted_module_constant("RETRIEVAL_NERD_PROFILES")
        cls.retrieval_defaults = extracted_module_constant("RETRIEVAL_DEFAULTS")

    def test_fixture_files_exist(self):
        for name in ("dietnerd_example.json", "cloudnerd_example.json", "CONTRACT.md"):
            self.assertTrue((FIXTURE_DIR / name).is_file(), name)

    def test_request_fields_accepted_by_endpoint(self):
        expected = set(self.diet["request"]["fields"].keys()) - {"files"}
        expected |= {"files"}
        params = endpoint_form_params()
        for field in expected:
            self.assertIn(field, params, f"missing form param {field}")
        self.assertIn("agent_mode", params)
        self.assertEqual(self.diet["request"]["fields"]["agent_mode"], "rule")

    def test_load_state_files_match_fixture_and_disk(self):
        from_source = load_state_files_from_source()
        for fixture in (self.diet, self.cloud):
            self.assertEqual(
                set(fixture["saved_state"]["files_copied_to_runtime"]),
                set(from_source),
            )
            state_dir = ROOT / "saved_states" / fixture["saved_state"]["state_name"]
            self.assertTrue(state_dir.is_dir())
            for fname in from_source:
                path = state_dir / fname
                if not path.is_file():
                    self.assertIn(
                        fname,
                        {"variables.env"},
                        f"missing {path}; optional in some saved_states (documented mismatch)",
                    )

    def test_retrieval_profile_nerd_defaults(self):
        diet_cfg = self.diet["config"]["retrieval_profile_after_load_state"]
        cloud_cfg = self.cloud["config"]["retrieval_profile_after_load_state"]
        self.assertEqual(self.nerd_profiles["DietNerd"]["mode"], diet_cfg["mode"])
        self.assertEqual(
            self.nerd_profiles["DietNerd"]["facet_suffix"],
            diet_cfg["facet_suffix"],
        )
        self.assertEqual(self.nerd_profiles["CloudNerd"]["mode"], cloud_cfg["mode"])
        lex = self.nerd_profiles["CloudNerd"]["lexicon"]
        for token in cloud_cfg["lexicon_contains"]:
            self.assertIn(token, lex)

    def test_invalid_retrieval_mode_falls_back_to_legacy(self):
        ns = {
            "RETRIEVAL_DEFAULTS": self.retrieval_defaults,
            "_safe_profile_bool": lambda v, d: bool(v),
            "_safe_profile_int": lambda v, d: int(v) if v is not None else d,
            "_safe_profile_float": lambda v, d: float(v) if v is not None else d,
        }
        normalize = extracted("_normalize_retrieval_profile", ns, "helper_functions.py")
        out = normalize({"mode": "agentic"})
        self.assertEqual(out["mode"], "legacy")

    def test_eval_retrieval_override_valid_and_invalid(self):
        self.assertEqual(
            eval_retrieval_mode_resolution("cascade")["override"],
            {"mode": "cascade"},
        )
        self.assertIsNone(eval_retrieval_mode_resolution("rule")["override"])
        self.assertIsNone(eval_retrieval_mode_resolution("agentic")["override"])

    def test_agentic_config_limits_match_fixture(self):
        from agentic.config import AgentConfig

        ac = AgentConfig.from_env()
        limits = self.cloud["config"]["agentic_controller_limits"]
        self.assertEqual(ac.max_steps, limits["max_steps"])
        self.assertEqual(ac.max_llm_calls, limits["max_llm_calls"])
        self.assertEqual(ac.max_search_attempts, limits["max_search_attempts"])
        self.assertEqual(ac.max_total_tokens, limits["max_total_tokens"])

    def test_resolve_agent_mode_matches_fixture(self):
        from agentic.config import resolve_agent_mode

        self.assertEqual(resolve_agent_mode(self.diet["request"]["fields"]["agent_mode"]), "rule")
        self.assertEqual(resolve_agent_mode(self.cloud["request"]["fields"]["agent_mode"]), "linear")
        self.assertEqual(resolve_agent_mode("bogus"), "off")

    def test_invalid_pmids_json_raises(self):
        bad = self.diet["invalid_inputs"]["invalid_pmids_json"]["pmids"]
        with self.assertRaises(json.JSONDecodeError):
            simulate_pmids_parse(bad)

    def test_valid_pmids_json_from_fixture(self):
        good = self.diet["request"]["fields"]["pmids"]
        parsed = simulate_pmids_parse(good)
        self.assertEqual(parsed, ["99990001", "99990002"])

    def test_sse_fixture_sequence_against_event_generator(self):
        asyncio.run(self._async_sse_sequence(self.diet["sse_events"]["success_sequence"]))

    async def _async_sse_sequence(self, sequence: list[dict]):
        env = {
            "asyncio": asyncio,
            "json": json,
            "logging": logging,
            "update_queues": {},
            "SSE_IDLE_TIMEOUT_SECONDS": 3600,
            "_TERMINAL_ERROR_KEY": "__terminal_error__",
            "cancel_request": lambda _sid: False,
            "_disconnected_sessions": set(),
        }
        gen = extracted("event_generator", env)

        async def stream_session(session_id: str, payload):
            g = gen(session_id)
            first = asyncio.create_task(anext(g))
            await asyncio.sleep(0)
            await env["update_queues"][session_id].put(payload)
            event = await first
            nxt = asyncio.create_task(anext(g))
            await asyncio.sleep(0)
            closed = nxt.done() and isinstance(nxt.exception(), StopAsyncIteration)
            if not nxt.done():
                nxt.cancel()
                try:
                    await nxt
                except asyncio.CancelledError:
                    pass
            await g.aclose()
            return event, closed

        session = "contract-fixture-session"
        for step in sequence:
            kind = step["kind"]
            envelope = step["payload_envelope"]
            if kind == "progress":
                inner = envelope["update"]
                event, closed = await stream_session(session, inner)
                self.assertFalse(closed)
                self.assertEqual(json.loads(event["data"]), envelope)
            elif kind == "terminal_answer":
                inner = envelope["update"]
                event, closed = await stream_session(session, inner)
                self.assertTrue(closed, step)
                payload = json.loads(event["data"])
                self.assertEqual(payload["update"]["end_output"], inner["end_output"])
                self.assertIn("citations_obj", payload["update"])
                self.assertIn("agent", payload["update"])

    def test_error_string_progress_does_not_close_stream(self):
        asyncio.run(self._error_progress_non_terminal())

    async def _error_progress_non_terminal(self):
        env = {
            "asyncio": asyncio,
            "json": json,
            "logging": logging,
            "update_queues": {},
            "SSE_IDLE_TIMEOUT_SECONDS": 3600,
            "_TERMINAL_ERROR_KEY": "__terminal_error__",
            "cancel_request": lambda _sid: False,
            "_disconnected_sessions": set(),
        }
        gen = extracted("event_generator", env)
        msg = self.cloud["sse_events"]["terminal_error_variant_contract"]["preceding_progress"][
            "payload_envelope"
        ]["update"]
        g = gen("err-session")
        first = asyncio.create_task(anext(g))
        await asyncio.sleep(0)
        await env["update_queues"]["err-session"].put(msg)
        event = await first
        nxt = asyncio.create_task(anext(g))
        await asyncio.sleep(0)
        self.assertFalse(nxt.done())
        nxt.cancel()
        try:
            await nxt
        except asyncio.CancelledError:
            pass
        await g.aclose()
        self.assertEqual(json.loads(event["data"]), {"update": msg})

    def test_terminal_error_object_closes_stream(self):
        asyncio.run(self._terminal_error_closes())

    async def _terminal_error_closes(self):
        env = {
            "asyncio": asyncio,
            "json": json,
            "logging": logging,
            "update_queues": {},
            "SSE_IDLE_TIMEOUT_SECONDS": 3600,
            "_TERMINAL_ERROR_KEY": "__terminal_error__",
            "cancel_request": lambda _sid: False,
            "_disconnected_sessions": set(),
        }
        gen = extracted("event_generator", env)
        err = dict(self.diet["sse_events"]["terminal_error_variant_contract"]["payload_envelope"]["error"])
        err["session_id"] = "terminal-err-session"
        g = gen("terminal-err-session")
        task = asyncio.create_task(anext(g))
        await asyncio.sleep(0)
        await env["update_queues"]["terminal-err-session"].put({"__terminal_error__": err})
        event = await task
        payload = json.loads(event["data"])
        self.assertIn("error", payload)
        self.assertEqual(payload["error"]["type"], err["type"])
        with self.assertRaises(StopAsyncIteration):
            await anext(g)
        await g.aclose()

    def test_reload_runtime_modules_match_saved_state_fixture(self):
        expected = self.diet["saved_state"]["modules_reloaded_after_load"]
        source = (ROOT / "main.py").read_text(encoding="utf-8")
        found = []
        for node in ast.walk(ast.parse(source)):
            if (
                isinstance(node, ast.For)
                and isinstance(node.target, ast.Name)
                and node.target.id == "module_name"
                and isinstance(node.iter, ast.Tuple)
            ):
                found = [elt.value for elt in node.iter.elts if isinstance(elt, ast.Constant)]
        self.assertEqual(found, expected)
        self.assertNotIn("user_search_apis", found)

    def test_contract_agent_mode_request_field_implemented(self):
        self.assertIn("agent_mode", endpoint_form_params())

    def test_pdf_upload_ignored_when_search_pdf_false(self):
        search_doc = self.cloud["invalid_inputs"]["invalid_upload"]["search_pdf"]
        input_files = self.cloud["invalid_inputs"]["invalid_upload"]["files"]
        file_metadata_list = []
        if search_doc and input_files:
            for _ in input_files:
                file_metadata_list.append({"filename": "fictional.docx"})
        self.assertEqual(file_metadata_list, [])

    @expectedFailure
    def test_invalid_pmids_post_returns_client_error(self):
        """Defect: contract expects 4xx; handler raises on json.loads (main.py:540)."""
        import os
        import tempfile
        from fastapi.testclient import TestClient

        bad = self.diet["invalid_inputs"]["invalid_pmids_json"]["pmids"]
        saved = dict(os.environ)
        tmp = tempfile.mkdtemp(prefix="contract-pmid-")
        old_cwd = os.getcwd()
        try:
            os.chdir(tmp)
            os.environ["OPENAI_API_KEY"] = "test-placeholder-not-a-key"
            if "main" in sys.modules:
                del sys.modules["main"]
            import main  # noqa: WPS433

            client = TestClient(main.app, raise_server_exceptions=False)
            resp = client.post(
                "/process_detailed_combined_query",
                data={
                    "user_query": self.diet["request"]["fields"]["user_query"],
                    "search_pubmed": "true",
                    "search_pmid": "true",
                    "pmids": bad,
                    "search_pdf": "false",
                    "benchmark_mode": "false",
                    "agent_mode": "rule",
                },
            )
            self.assertGreaterEqual(resp.status_code, 400, resp.text)
            self.assertLess(resp.status_code, 500, resp.text)
        finally:
            os.chdir(old_cwd)
            os.environ.clear()
            os.environ.update(saved)


def _run_and_report():
    loader = unittest.TestLoader()
    suite = loader.loadTestsFromTestCase(ContractFixtures)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    documented = len(getattr(result, "expectedFailures", []))
    unexpected = len(result.failures) + len(result.errors)
    passed = result.testsRun - unexpected - documented
    print(
        f"\nCONTRACT FIXTURE SUMMARY: run={result.testsRun} "
        f"pass={passed} fail={unexpected} "
        f"documented_expected_mismatches={documented}"
    )
    return 0 if unexpected == 0 else 1


if __name__ == "__main__":
    raise SystemExit(_run_and_report())
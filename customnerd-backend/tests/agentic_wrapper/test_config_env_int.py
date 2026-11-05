"""Non-finite and malformed integer env values fall back to the default (never raise)."""
import pytest

from agentic.config import AgentConfig, _env_int

BAD = ["inf", "-inf", "Infinity", "-Infinity", "1e400", "-1e400", "nan", "NaN", "abc", "1,5", "0x10"]


@pytest.mark.parametrize("raw", BAD)
def test_bad_value_falls_back_to_default(monkeypatch, raw):
    monkeypatch.setenv("AGENT_TEST_INT", raw)
    assert _env_int("AGENT_TEST_INT", 12, 3, 100) == 12


@pytest.mark.parametrize("raw", ["inf", "1e400", "nan"])
def test_agent_config_from_env_survives_bad_max_steps(monkeypatch, raw):
    monkeypatch.setenv("AGENT_MAX_STEPS", raw)
    assert AgentConfig.from_env().max_steps == 12


@pytest.mark.parametrize("name,raw,expected", [
    ("AGENT_MAX_LLM_CALLS", "inf", 60),
    ("AGENT_MAX_TOTAL_TOKENS", "1e400", 200_000),
    ("AGENT_MAX_SECONDS", "-inf", 900),
])
def test_other_agent_limits_survive_non_finite(monkeypatch, name, raw, expected):
    monkeypatch.setenv(name, raw)
    cfg = AgentConfig.from_env()
    assert {"AGENT_MAX_LLM_CALLS": cfg.max_llm_calls, "AGENT_MAX_TOTAL_TOKENS": cfg.max_total_tokens,
            "AGENT_MAX_SECONDS": cfg.max_seconds}[name] == expected


def test_valid_and_clamped_values_unchanged(monkeypatch):
    monkeypatch.setenv("AGENT_TEST_INT", "7")
    assert _env_int("AGENT_TEST_INT", 12, 3, 100) == 7
    monkeypatch.setenv("AGENT_TEST_INT", "1000")
    assert _env_int("AGENT_TEST_INT", 12, 3, 100) == 100
    monkeypatch.setenv("AGENT_TEST_INT", "1")
    assert _env_int("AGENT_TEST_INT", 12, 3, 100) == 3

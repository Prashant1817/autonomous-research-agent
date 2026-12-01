"""Tests for deliberate failure injection, retry limit enforcement, and recovery."""

from __future__ import annotations

import json
from pathlib import Path

from agent import AutonomousResearchAgent, LLMClientError, LLMResponse, LLMToolCall
from tests.test_agent import MockLLMClient, _StubSearchTool
from utils import AgentConfig, ExecutionLogStore, FailureInjector, FailureRule, setup_logger


def test_failure_injector_disabled_by_default() -> None:
    injector = FailureInjector(
        enabled=False,
        rules=[FailureRule(target="web_search", failure_type="timeout", fail_count=2)],
    )
    injector.maybe_trigger("web_search")  # Must not raise
    assert injector.history == []


def test_agent_detects_and_recovers_from_injected_tool_timeout(tmp_path: Path) -> None:
    plan_json = json.dumps(
        {"steps": [{"step_number": 1, "description": "Search web", "suggested_tool": "web_search"}]}
    )
    search_call = LLMResponse(
        content="",
        tool_calls=[
            LLMToolCall(
                id="search_1",
                name="web_search",
                arguments_raw='{"query": "Python 3.13 release notes"}',
            )
        ],
    )
    retry_search_call = LLMResponse(
        content="",
        tool_calls=[
            LLMToolCall(
                id="search_2",
                name="web_search",
                arguments_raw='{"query": "Python 3.13 release notes"}',
            )
        ],
    )
    final_json = json.dumps(
        {
            "key_findings": ["Python 3.13 release article retrieved after retrying timeout."],
            "source_urls": ["https://example.org/research-article"],
            "final_conclusion": "Recovered from transient search timeout via retry.",
        }
    )

    mock_llm = MockLLMClient(
        [
            LLMResponse(content=plan_json),
            search_call,
            retry_search_call,
            LLMResponse(content=final_json),
        ]
    )

    # [TEST-ONLY FAILURE INJECTION] Fail first web_search call, succeed on retry
    injector = FailureInjector(
        enabled=True,
        rules=[
            FailureRule(
                target="web_search",
                failure_type="timeout",
                fail_count=1,
                message="Simulated network timeout during search.",
            )
        ],
    )

    config = AgentConfig(
        llm_api_key="test-key-only",
        max_agent_steps=6,
        max_tool_calls=6,
        max_retries=2,
        outputs_dir=tmp_path / "outputs",
    )
    log_store = ExecutionLogStore()
    logger = setup_logger("test_recovery", log_store=log_store)

    agent = AutonomousResearchAgent(
        config=config,
        llm_client=mock_llm,
        tools={"web_search": _StubSearchTool()},
        log_store=log_store,
        failure_injector=injector,
        logger=logger,
    )

    result = agent.run("Research Python 3.13 release notes")

    assert len(injector.history) == 1
    assert len(result.errors) == 1
    assert result.errors[0].error_type == "timeout"
    assert result.errors[0].recovered is True
    assert result.completed_successfully is True
    assert result.report.source_urls == ["https://example.org/research-article"]


def test_retry_limit_enforced_when_failures_persist(tmp_path: Path) -> None:
    plan_json = json.dumps(
        {"steps": [{"step_number": 1, "description": "Search web", "suggested_tool": "web_search"}]}
    )
    repeated_call = LLMResponse(
        content="",
        tool_calls=[
            LLMToolCall(
                id="search_retry",
                name="web_search",
                arguments_raw='{"query": "persistent failure test"}',
            )
        ],
    )
    final_json = json.dumps(
        {
            "key_findings": ["Search failed persistently after reaching max_retries=1."],
            "source_urls": [],
            "final_conclusion": "Reported unrecoverable search failure accurately.",
        }
    )

    mock_llm = MockLLMClient(
        [
            LLMResponse(content=plan_json),
            repeated_call,  # Attempt 1 (initial) -> injected failure
            repeated_call,  # Attempt 2 (retry 1) -> injected failure (retries_remaining=0)
            repeated_call,  # Attempt 3 -> blocked by ToolExecutor retry_limit_exceeded
            LLMResponse(content=final_json),
        ]
    )

    injector = FailureInjector(
        enabled=True,
        rules=[FailureRule(target="web_search", failure_type="http_error", fail_count=5)],
    )
    config = AgentConfig(
        llm_api_key="test-key-only",
        max_agent_steps=6,
        max_tool_calls=6,
        max_retries=1,
        outputs_dir=tmp_path / "outputs",
    )

    agent = AutonomousResearchAgent(
        config=config,
        llm_client=mock_llm,
        tools={"web_search": _StubSearchTool()},
        failure_injector=injector,
    )
    result = agent.run("Test persistent failure reporting")

    assert len(result.errors) == 3
    assert result.errors[-1].error_type == "retry_limit_exceeded"
    assert all(not err.recovered for err in result.errors)


def test_llm_api_failure_during_loop_returns_safe_report(tmp_path: Path) -> None:
    plan_json = json.dumps(
        {"steps": [{"step_number": 1, "description": "Search web", "suggested_tool": "web_search"}]}
    )
    mock_llm = MockLLMClient(
        [
            LLMResponse(content=plan_json),
            LLMClientError("Simulated 503 LLM outage", error_type="http_error"),
        ]
    )

    agent = AutonomousResearchAgent(
        config=AgentConfig(llm_api_key="test-key-only", outputs_dir=tmp_path / "outputs"),
        llm_client=mock_llm,
        tools={"web_search": _StubSearchTool()},
    )
    result = agent.run("Test LLM outage mid-run")

    assert result.completed_successfully is False
    assert len(result.errors) == 1
    assert result.errors[0].component == "llm"
    assert "could not be completed" in result.report.final_conclusion.lower()

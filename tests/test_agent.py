"""Unit and integration tests for planner, executor, agent loop, and safety limits.

Note: Uses an explicit MockLLMClient for deterministic CI testing without external LLM calls.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from agent import (
    AutonomousResearchAgent,
    BaseLLMClient,
    LLMClientError,
    LLMResponse,
    LLMToolCall,
    PlanningError,
    save_report_artifacts,
)
from tools.base import BaseTool, ToolResult
from tools.calculator import CalculatorTool
from pydantic import BaseModel, Field
from utils import AgentConfig, ExecutionLogStore, setup_logger


class _MockSearchInput(BaseModel):
    query: str = Field(..., min_length=2)
    max_results: int = 5


class _MockSearchOutput(BaseModel):
    query: str
    result_count: int
    results: list[dict[str, str]]


class _StubSearchTool(BaseTool):
    name = "web_search"
    description = "Test stub web search tool."
    input_model = _MockSearchInput
    output_model = _MockSearchOutput

    def _execute(self, validated_input: _MockSearchInput) -> ToolResult:
        return ToolResult(
            tool_name=self.name,
            success=True,
            data={
                "query": validated_input.query,
                "result_count": 1,
                "results": [
                    {
                        "title": "Test Source",
                        "url": "https://example.org/research-article",
                        "snippet": "Verified snippet from stub search.",
                    }
                ],
            },
        )


class MockLLMClient(BaseLLMClient):
    """Deterministic scripted LLM client for automated pytest verification."""

    def __init__(self, responses: list[LLMResponse | Exception]) -> None:
        self._responses = list(responses)
        self.calls: list[list[dict[str, Any]]] = []

    def chat_completion(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        temperature: float = 0.2,
    ) -> LLMResponse:
        self.calls.append(list(messages))
        if not self._responses:
            raise AssertionError("MockLLMClient ran out of scripted responses.")
        item = self._responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def _build_config(tmp_path: Path, max_steps: int = 8, max_tool_calls: int = 10) -> AgentConfig:
    return AgentConfig(
        llm_api_key="test-key-only",
        max_agent_steps=max_steps,
        max_tool_calls=max_tool_calls,
        max_retries=2,
        outputs_dir=tmp_path / "outputs",
    )


def test_full_plan_execute_and_report_pipeline(tmp_path: Path) -> None:
    plan_json = json.dumps(
        {
            "steps": [
                {"step_number": 1, "description": "Search for topic", "suggested_tool": "web_search"},
                {"step_number": 2, "description": "Compute metric", "suggested_tool": "calculator"},
                {"step_number": 3, "description": "Synthesize report", "suggested_tool": "none"},
            ]
        }
    )
    final_json = json.dumps(
        {
            "key_findings": ["Test Source confirms bounded loops improve reliability."],
            "source_urls": ["https://example.org/research-article"],
            "final_conclusion": "Bounded tool loops with validation work reliably.",
        }
    )

    mock_llm = MockLLMClient(
        [
            LLMResponse(content=plan_json),
            LLMResponse(
                content="",
                tool_calls=[
                    LLMToolCall(
                        id="call_1",
                        name="web_search",
                        arguments_raw='{"query": "bounded agent loops"}',
                    )
                ],
            ),
            LLMResponse(
                content="",
                tool_calls=[
                    LLMToolCall(
                        id="call_2",
                        name="calculator",
                        arguments_raw='{"expression": "100 / 4"}',
                    )
                ],
            ),
            LLMResponse(content=final_json),
        ]
    )

    config = _build_config(tmp_path)
    log_store = ExecutionLogStore()
    logger = setup_logger("test_agent", log_store=log_store)
    tools = {"web_search": _StubSearchTool(), "calculator": CalculatorTool()}

    agent = AutonomousResearchAgent(
        config=config,
        llm_client=mock_llm,
        tools=tools,
        log_store=log_store,
        logger=logger,
    )

    events: list[str] = []
    result = agent.run(
        "Research bounded agent loops",
        on_event=lambda e: events.append(str(e["type"])),
    )

    assert "plan_created" in events
    assert "tool_executed" in events
    assert "completed" in events
    assert len(result.plan.steps) == 3
    assert result.report.tools_used == ["web_search", "calculator"]
    assert result.report.source_urls == ["https://example.org/research-article"]
    assert result.stopped_due_to_limit is False
    assert len(result.logs) > 0

    json_path, md_path = save_report_artifacts(result, config.outputs_dir, prefix="unit_test")
    assert json_path.exists()
    assert md_path.exists()
    assert "Autonomous Web Research Report" in md_path.read_text(encoding="utf-8")


def test_planner_handles_llm_api_failure(tmp_path: Path) -> None:
    mock_llm = MockLLMClient([LLMClientError("Simulated API outage", error_type="http_error")])
    agent = AutonomousResearchAgent(
        config=_build_config(tmp_path),
        llm_client=mock_llm,
        tools={"web_search": _StubSearchTool()},
    )
    with pytest.raises(PlanningError):
        agent.create_plan("Compare Python web frameworks")


def test_safety_limit_prevents_infinite_loop(tmp_path: Path) -> None:
    plan_json = json.dumps(
        {"steps": [{"step_number": 1, "description": "Search repeatedly", "suggested_tool": "web_search"}]}
    )
    infinite_tool_call = LLMResponse(
        content="",
        tool_calls=[
            LLMToolCall(
                id="call_loop",
                name="web_search",
                arguments_raw='{"query": "infinite loop test"}',
            )
        ],
    )
    fallback_json = json.dumps(
        {
            "key_findings": ["Collected partial source before hitting safety limit."],
            "source_urls": ["https://example.org/research-article"],
            "final_conclusion": "Stopped at max_agent_steps safety limit.",
        }
    )

    mock_llm = MockLLMClient(
        [
            LLMResponse(content=plan_json),
            infinite_tool_call,
            infinite_tool_call,
            LLMResponse(content=fallback_json),
        ]
    )

    config = _build_config(tmp_path, max_steps=2, max_tool_calls=10)
    agent = AutonomousResearchAgent(
        config=config,
        llm_client=mock_llm,
        tools={"web_search": _StubSearchTool()},
    )
    result = agent.run("Test safety step limit")

    assert result.stopped_due_to_limit is True
    assert result.steps_used == 2
    assert result.report.metadata["stopped_due_to_limit"] is True


def test_rejects_unknown_tool_gracefully(tmp_path: Path) -> None:
    plan_json = json.dumps(
        {"steps": [{"step_number": 1, "description": "Search web", "suggested_tool": "web_search"}]}
    )
    final_json = json.dumps(
        {
            "key_findings": ["Recovered from unknown tool call using valid search tool."],
            "source_urls": ["https://example.org/research-article"],
            "final_conclusion": "Recovered cleanly.",
        }
    )

    mock_llm = MockLLMClient(
        [
            LLMResponse(content=plan_json),
            LLMResponse(
                content="",
                tool_calls=[
                    LLMToolCall(id="bad_1", name="python_exec", arguments_raw='{"code": "1+1"}')
                ],
            ),
            LLMResponse(
                content="",
                tool_calls=[
                    LLMToolCall(
                        id="good_2",
                        name="web_search",
                        arguments_raw='{"query": "valid search"}',
                    )
                ],
            ),
            LLMResponse(content=final_json),
        ]
    )

    agent = AutonomousResearchAgent(
        config=_build_config(tmp_path),
        llm_client=mock_llm,
        tools={"web_search": _StubSearchTool()},
    )
    result = agent.run("Test unknown tool rejection")

    assert len(result.errors) == 1
    assert result.errors[0].component == "python_exec"
    assert result.errors[0].recovered is True

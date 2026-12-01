"""Core autonomous tool-calling agent loop and structured report builder."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse

from agent.executor import ToolExecutor
from agent.llm_client import BaseLLMClient, LLMClientError, LLMResponse
from agent.models import (
    ActionRecord,
    AgentRunResult,
    ErrorRecoveryRecord,
    ResearchPlan,
    StructuredReport,
)
from agent.planner import ResearchPlanner
from agent.prompts import (
    EXECUTOR_SYSTEM_PROMPT,
    SYNTHESIS_FALLBACK_PROMPT,
    extract_json_object,
)
from tools.base import BaseTool, ToolResult
from utils.config import AgentConfig
from utils.failure_injection import FailureInjector
from utils.logger import ExecutionLogStore


EventCallback = Callable[[dict[str, Any]], None]


class AutonomousResearchAgent:
    """Plans, executes tools in an LLM-driven loop, recovers from errors, and builds a report."""

    def __init__(
        self,
        config: AgentConfig,
        llm_client: BaseLLMClient,
        tools: dict[str, BaseTool],
        log_store: ExecutionLogStore | None = None,
        failure_injector: FailureInjector | None = None,
        logger: logging.Logger | None = None,
    ) -> None:
        self.config = config
        self.llm_client = llm_client
        self.tools = tools
        self.log_store = log_store or ExecutionLogStore()
        self.failure_injector = failure_injector
        self.logger = logger or logging.getLogger("research_agent")

        self.planner = ResearchPlanner(
            llm_client=llm_client,
            logger=self.logger,
            max_retries=config.max_retries,
        )
        self.executor = ToolExecutor(
            tools=tools,
            max_retries=config.max_retries,
            failure_injector=failure_injector,
            logger=self.logger,
        )

    def create_plan(self, goal: str) -> ResearchPlan:
        """Create a dynamic multi-step research plan before execution."""
        return self.planner.create_plan(goal)

    def run(self, goal: str, on_event: EventCallback | None = None) -> AgentRunResult:
        """Create a plan and immediately execute the research loop."""
        plan = self.create_plan(goal)
        self._emit(on_event, {"type": "plan_created", "plan": plan.model_dump()})
        return self.execute_plan(goal=goal, plan=plan, on_event=on_event)

    def execute_plan(
        self,
        goal: str,
        plan: ResearchPlan,
        on_event: EventCallback | None = None,
    ) -> AgentRunResult:
        """Execute the tool-calling agent loop against `plan` with strict safety limits."""
        self.logger.info(
            "Starting autonomous execution loop.",
            extra={
                "stage": "agent_loop",
                "details": {
                    "max_steps": self.config.max_agent_steps,
                    "max_tool_calls": self.config.max_tool_calls,
                    "max_retries": self.config.max_retries,
                },
            },
        )

        messages: list[dict[str, Any]] = [
            {"role": "system", "content": EXECUTOR_SYSTEM_PROMPT},
            {
                "role": "user",
                "content": (
                    f"User Research Goal: {goal.strip()}\n\n"
                    f"Research Plan:\n" + "\n".join(plan.as_text_list()) + "\n\n"
                    "Execute this plan step by step using the available tools. "
                    "When ready, return the final structured JSON report."
                ),
            },
        ]

        actions: list[ActionRecord] = []
        errors: list[ErrorRecoveryRecord] = []
        tools_used: list[str] = []
        observed_urls: list[str] = []
        pending_error_indices: list[int] = []

        steps_used = 0
        tool_calls_used = 0
        stopped_due_to_limit = False
        completed_successfully = True
        final_payload: dict[str, Any] | None = None

        tool_schemas = self.executor.tool_schemas()

        while steps_used < self.config.max_agent_steps:
            steps_used += 1
            self.logger.info(
                f"Agent step {steps_used}/{self.config.max_agent_steps}.",
                extra={"stage": "agent_loop"},
            )
            self._emit(
                on_event,
                {"type": "step_started", "step": steps_used, "max_steps": self.config.max_agent_steps},
            )

            try:
                llm_response = self.llm_client.chat_completion(
                    messages=messages,
                    tools=tool_schemas,
                )
            except LLMClientError as exc:
                self.logger.error(
                    f"LLM API failure at step {steps_used}: {exc}",
                    extra={"stage": "error"},
                )
                errors.append(
                    ErrorRecoveryRecord(
                        step_index=steps_used,
                        component="llm",
                        error_type=exc.error_type,
                        error_message=str(exc),
                        recovery_action="Aborted loop safely and synthesized fallback report from collected data.",
                        recovered=False,
                    )
                )
                completed_successfully = False
                break

            # Case A: LLM wants to call one or more tools
            if llm_response.tool_calls:
                assistant_msg: dict[str, Any] = {
                    "role": "assistant",
                    "content": llm_response.content or "",
                    "tool_calls": [
                        {
                            "id": tc.id,
                            "type": "function",
                            "function": {
                                "name": tc.name,
                                "arguments": tc.arguments_raw,
                            },
                        }
                        for tc in llm_response.tool_calls
                    ],
                }
                messages.append(assistant_msg)

                for tc in llm_response.tool_calls:
                    if tool_calls_used >= self.config.max_tool_calls:
                        stopped_due_to_limit = True
                        limit_msg = (
                            f"Safety limit reached: max_tool_calls ({self.config.max_tool_calls}) exceeded."
                        )
                        self.logger.warning(limit_msg, extra={"stage": "safety"})
                        actions.append(
                            ActionRecord(
                                step_index=steps_used,
                                action_type="safety_stop",
                                tool_name=tc.name,
                                observation=limit_msg,
                                success=False,
                            )
                        )
                        messages.append(
                            {
                                "role": "tool",
                                "tool_call_id": tc.id,
                                "name": tc.name,
                                "content": json.dumps(
                                    {
                                        "tool_name": tc.name,
                                        "success": False,
                                        "error_type": "limit_exceeded",
                                        "error_message": limit_msg,
                                        "retryable": False,
                                    }
                                ),
                            }
                        )
                        break

                    tool_calls_used += 1
                    result, parsed_args = self.executor.execute(tc.name, tc.arguments_raw)
                    if tc.name in self.tools and tc.name not in tools_used:
                        tools_used.append(tc.name)

                    obs_summary = self._summarize_tool_result(result)
                    actions.append(
                        ActionRecord(
                            step_index=steps_used,
                            action_type="tool_call",
                            tool_name=tc.name,
                            tool_input=parsed_args,
                            observation=obs_summary,
                            success=result.success,
                            duration_ms=result.duration_ms,
                        )
                    )
                    self._emit(
                        on_event,
                        {
                            "type": "tool_executed",
                            "step": steps_used,
                            "tool_name": tc.name,
                            "tool_input": parsed_args,
                            "success": result.success,
                            "observation": obs_summary,
                        },
                    )

                    if result.success:
                        self._collect_urls_from_result(result, observed_urls)
                        # Mark earlier pending tool errors as recovered when a subsequent tool succeeds
                        while pending_error_indices:
                            err_idx = pending_error_indices.pop(0)
                            errors[err_idx].recovered = True
                            errors[err_idx].recovery_action = (
                                f"Recovered via subsequent '{tc.name}' call at step {steps_used}."
                            )
                    else:
                        errors.append(
                            ErrorRecoveryRecord(
                                step_index=steps_used,
                                component=tc.name,
                                error_type=result.error_type or "tool_error",
                                error_message=result.error_message or "Unknown tool error.",
                                recovery_action="Returned error to LLM to decide retry or fallback.",
                                recovered=False,
                            )
                        )
                        pending_error_indices.append(len(errors) - 1)

                    messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": tc.id,
                            "name": tc.name,
                            "content": result.to_llm_message(),
                        }
                    )

                if stopped_due_to_limit:
                    break
                continue

            # Case B: LLM returned final text/JSON (no tool calls)
            parsed_final = self._try_parse_final_report(llm_response)
            if parsed_final is not None:
                final_payload = parsed_final
                actions.append(
                    ActionRecord(
                        step_index=steps_used,
                        action_type="final_synthesis",
                        observation="LLM produced the final structured research report.",
                        success=True,
                    )
                )
                break

            # If LLM sent plain text instead of valid JSON, ask once to format as JSON
            self.logger.warning(
                f"LLM response at step {steps_used} was not valid report JSON; requesting JSON format.",
                extra={"stage": "agent_loop"},
            )
            messages.append({"role": "assistant", "content": llm_response.content})
            messages.append(
                {
                    "role": "user",
                    "content": (
                        "Please return ONLY valid JSON with keys "
                        "`key_findings`, `source_urls`, and `final_conclusion`."
                    ),
                }
            )
        else:
            stopped_due_to_limit = True
            self.logger.warning(
                f"Safety limit reached: max_agent_steps ({self.config.max_agent_steps}).",
                extra={"stage": "safety"},
            )

        if final_payload is None:
            if stopped_due_to_limit:
                actions.append(
                    ActionRecord(
                        step_index=steps_used,
                        action_type="safety_stop",
                        observation=(
                            f"Stopped loop at safety limit "
                            f"(steps={steps_used}/{self.config.max_agent_steps}, "
                            f"tool_calls={tool_calls_used}/{self.config.max_tool_calls})."
                        ),
                        success=False,
                    )
                )
            final_payload = self._run_fallback_synthesis(messages, actions, errors)

        self._update_plan_statuses(plan, completed_successfully, stopped_due_to_limit)

        report = self._build_structured_report(
            goal=goal,
            plan=plan,
            actions=actions,
            tools_used=tools_used,
            observed_urls=observed_urls,
            errors=errors,
            final_payload=final_payload,
            steps_used=steps_used,
            tool_calls_used=tool_calls_used,
            stopped_due_to_limit=stopped_due_to_limit,
        )

        self.logger.info(
            "Research run finished.",
            extra={
                "stage": "agent_loop",
                "details": {
                    "steps_used": steps_used,
                    "tool_calls_used": tool_calls_used,
                    "errors_recorded": len(errors),
                    "stopped_due_to_limit": stopped_due_to_limit,
                },
            },
        )
        self._emit(on_event, {"type": "completed", "report": report.model_dump()})

        return AgentRunResult(
            goal=goal,
            plan=plan,
            actions=actions,
            errors=errors,
            report=report,
            logs=AgentRunResult.serialize_logs(self.log_store.get_entries()),
            steps_used=steps_used,
            tool_calls_used=tool_calls_used,
            stopped_due_to_limit=stopped_due_to_limit,
            completed_successfully=completed_successfully,
        )

    def _run_fallback_synthesis(
        self,
        messages: list[dict[str, Any]],
        actions: list[ActionRecord],
        errors: list[ErrorRecoveryRecord],
    ) -> dict[str, Any]:
        """Ask the LLM once without tools to summarize verified evidence collected so far."""
        has_successful_tool = any(
            a.action_type == "tool_call" and a.success for a in actions
        )
        if not has_successful_tool:
            error_summary = "; ".join(e.error_message for e in errors) or "No successful tool observations."
            return {
                "key_findings": [
                    "No verified web findings could be retrieved during this run."
                ],
                "source_urls": [],
                "final_conclusion": (
                    f"The research task could not be completed due to execution errors or limits: {error_summary}"
                ),
            }

        try:
            synth_messages = list(messages) + [
                {"role": "user", "content": SYNTHESIS_FALLBACK_PROMPT}
            ]
            response = self.llm_client.chat_completion(messages=synth_messages, tools=None)
            parsed = self._try_parse_final_report(response)
            if parsed is not None:
                return parsed
            return {
                "key_findings": [response.content] if response.content else ["Partial observations collected."],
                "source_urls": [],
                "final_conclusion": response.content or "Completed partial synthesis after reaching safety limit.",
            }
        except LLMClientError as exc:
            return {
                "key_findings": [
                    a.observation for a in actions if a.action_type == "tool_call" and a.success
                ],
                "source_urls": [],
                "final_conclusion": (
                    f"Reached safety limit or LLM failure ({exc}). Partial tool observations are listed above."
                ),
            }

    @staticmethod
    def _try_parse_final_report(response: LLMResponse) -> dict[str, Any] | None:
        if not response.content:
            return None
        try:
            parsed = extract_json_object(response.content)
        except Exception:
            return None

        if "final_conclusion" not in parsed and "key_findings" not in parsed:
            return None
        return parsed

    @staticmethod
    def _summarize_tool_result(result: ToolResult) -> str:
        if not result.success:
            return f"ERROR [{result.error_type}]: {result.error_message}"
        if result.tool_name == "web_search":
            count = result.data.get("result_count", 0)
            query = result.data.get("query", "")
            return f"Returned {count} search results for query '{query}'."
        if result.tool_name == "webpage_reader":
            title = result.data.get("title", "Untitled")
            length = result.data.get("content_length", 0)
            url = result.data.get("final_url") or result.data.get("url", "")
            return f"Extracted {length} chars from '{title}' ({url})."
        if result.tool_name == "calculator":
            expr = result.data.get("expression", "")
            val = result.data.get("result", "")
            return f"Computed `{expr}` = {val}."
        return f"Tool '{result.tool_name}' succeeded."

    @staticmethod
    def _collect_urls_from_result(result: ToolResult, observed_urls: list[str]) -> None:
        def _add_if_valid(candidate: str) -> None:
            cleaned = candidate.strip()
            parsed = urlparse(cleaned)
            if parsed.scheme in {"http", "https"} and parsed.netloc and cleaned not in observed_urls:
                observed_urls.append(cleaned)

        if result.tool_name == "web_search":
            for item in result.data.get("results", []):
                if isinstance(item, dict) and item.get("url"):
                    _add_if_valid(str(item["url"]))
        elif result.tool_name == "webpage_reader":
            for key in ("final_url", "url"):
                if result.data.get(key):
                    _add_if_valid(str(result.data[key]))

    @staticmethod
    def _update_plan_statuses(
        plan: ResearchPlan,
        completed_successfully: bool,
        stopped_due_to_limit: bool,
    ) -> None:
        final_status = "completed" if (completed_successfully and not stopped_due_to_limit) else "partial"
        for step in plan.steps:
            step.status = final_status

    @staticmethod
    def _build_structured_report(
        goal: str,
        plan: ResearchPlan,
        actions: list[ActionRecord],
        tools_used: list[str],
        observed_urls: list[str],
        errors: list[ErrorRecoveryRecord],
        final_payload: dict[str, Any],
        steps_used: int,
        tool_calls_used: int,
        stopped_due_to_limit: bool,
    ) -> StructuredReport:
        raw_findings = final_payload.get("key_findings") or []
        if isinstance(raw_findings, str):
            findings = [raw_findings]
        else:
            findings = [str(item).strip() for item in raw_findings if str(item).strip()]

        # Keep only valid HTTP/HTTPS URLs; prefer URLs actually observed in tool outputs
        raw_urls = final_payload.get("source_urls") or []
        verified_urls: list[str] = []
        observed_set = set(observed_urls)
        for candidate in raw_urls:
            s = str(candidate).strip()
            if s in observed_set and s not in verified_urls:
                verified_urls.append(s)
        for url in observed_urls:
            if url not in verified_urls:
                verified_urls.append(url)

        action_lines = [
            (
                f"Step {a.step_index} [{a.action_type}"
                + (f" -> {a.tool_name}" if a.tool_name else "")
                + f"]: {a.observation}"
            )
            for a in actions
        ]

        error_lines = [
            (
                f"Step {e.step_index} ({e.component} | {e.error_type}): {e.error_message} "
                f"| Recovery: {e.recovery_action} (recovered={e.recovered})"
            )
            for e in errors
        ]

        conclusion = str(
            final_payload.get("final_conclusion")
            or "Research completed. Review key findings and verified sources above."
        ).strip()

        return StructuredReport(
            user_goal=goal.strip(),
            plan=plan.as_text_list(),
            actions_performed=action_lines,
            tools_used=tools_used,
            key_findings=findings,
            source_urls=verified_urls,
            errors_and_recovery_attempts=error_lines,
            final_conclusion=conclusion,
            metadata={
                "steps_used": steps_used,
                "tool_calls_used": tool_calls_used,
                "stopped_due_to_limit": stopped_due_to_limit,
                "error_count": len(errors),
            },
        )

    @staticmethod
    def _emit(on_event: EventCallback | None, event: dict[str, Any]) -> None:
        if on_event is not None:
            on_event(event)


def save_report_artifacts(
    result: AgentRunResult,
    outputs_dir: Path,
    prefix: str = "report",
) -> tuple[Path, Path]:
    """Persist JSON and Markdown reports to `outputs_dir` and return their paths."""
    outputs_dir.mkdir(parents=True, exist_ok=True)
    json_path = outputs_dir / f"{prefix}.json"
    md_path = outputs_dir / f"{prefix}.md"
    json_path.write_text(result.report.to_json(), encoding="utf-8")
    md_path.write_text(result.report.to_markdown(), encoding="utf-8")
    return json_path, md_path

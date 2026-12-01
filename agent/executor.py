"""Tool execution engine with input validation, retry accounting, and error reporting."""

from __future__ import annotations

import json
import logging
from typing import Any

from tools.base import BaseTool, ToolResult
from utils.failure_injection import FailureInjector


class ToolExecutor:
    """Executes registered tools safely and enforces per-action retry limits."""

    def __init__(
        self,
        tools: dict[str, BaseTool],
        max_retries: int = 2,
        failure_injector: FailureInjector | None = None,
        logger: logging.Logger | None = None,
    ) -> None:
        self.tools = tools
        self.max_retries = max(0, max_retries)
        self.failure_injector = failure_injector
        self.logger = logger or logging.getLogger("research_agent")
        self._failure_counts: dict[str, int] = {}

    def tool_schemas(self) -> list[dict[str, Any]]:
        """Return OpenAI-compatible schemas for all registered tools."""
        return [tool.openai_schema() for tool in self.tools.values()]

    def execute(self, tool_name: str, arguments_raw: str) -> tuple[ToolResult, dict[str, Any]]:
        """Parse arguments, execute the requested tool, and track retry limits.

        Returns `(ToolResult, parsed_args)`.
        """
        if tool_name not in self.tools:
            result = ToolResult(
                tool_name=tool_name or "unknown",
                success=False,
                error_type="validation_error",
                error_message=(
                    f"Unknown tool '{tool_name}'. Available tools: {sorted(self.tools.keys())}."
                ),
                retryable=False,
            )
            self.logger.warning(
                f"Rejected unknown tool request '{tool_name}'.",
                extra={"stage": "executor"},
            )
            return result, {}

        try:
            parsed_args = json.loads(arguments_raw) if arguments_raw.strip() else {}
        except json.JSONDecodeError as exc:
            result = ToolResult(
                tool_name=tool_name,
                success=False,
                error_type="validation_error",
                error_message=f"Malformed JSON arguments for tool '{tool_name}': {exc}",
                retryable=True,
            )
            self.logger.warning(
                f"Invalid JSON arguments for '{tool_name}': {exc}",
                extra={"stage": "executor"},
            )
            return result, {}

        if not isinstance(parsed_args, dict):
            result = ToolResult(
                tool_name=tool_name,
                success=False,
                error_type="validation_error",
                error_message=f"Arguments for '{tool_name}' must be a JSON object.",
                retryable=True,
            )
            return result, {}

        action_key = self._action_key(tool_name, parsed_args)
        prior_failures = self._failure_counts.get(action_key, 0)
        if prior_failures > self.max_retries:
            result = ToolResult(
                tool_name=tool_name,
                success=False,
                error_type="retry_limit_exceeded",
                error_message=(
                    f"Retry limit ({self.max_retries}) exceeded for '{tool_name}' with these inputs. "
                    "Choose a different query, URL, or tool, or report the failure."
                ),
                retryable=False,
            )
            self.logger.warning(
                f"Blocked call to '{tool_name}': retry limit ({self.max_retries}) exceeded.",
                extra={"stage": "executor"},
            )
            return result, parsed_args

        self.logger.info(
            f"Executing tool '{tool_name}' with args={parsed_args}",
            extra={"stage": "tool", "details": {"tool": tool_name, "args": parsed_args}},
        )

        tool = self.tools[tool_name]
        result = tool.run(parsed_args, failure_injector=self.failure_injector)

        if result.success:
            self.logger.info(
                f"Tool '{tool_name}' succeeded in {result.duration_ms}ms.",
                extra={"stage": "tool", "details": {"tool": tool_name, "duration_ms": result.duration_ms}},
            )
        else:
            failures_now = prior_failures + 1
            self._failure_counts[action_key] = failures_now
            retries_remaining = max(0, (self.max_retries + 1) - failures_now)
            if retries_remaining == 0:
                result.retryable = False
            result.error_message = (
                f"{result.error_message} "
                f"(attempt {failures_now}/{self.max_retries + 1}, "
                f"retries_remaining={retries_remaining})"
            )
            self.logger.warning(
                f"Tool '{tool_name}' failed [{result.error_type}]: {result.error_message}",
                extra={
                    "stage": "error",
                    "details": {
                        "tool": tool_name,
                        "error_type": result.error_type,
                        "retries_remaining": retries_remaining,
                    },
                },
            )

        return result, parsed_args

    @staticmethod
    def _action_key(tool_name: str, args: dict[str, Any]) -> str:
        return f"{tool_name}:{json.dumps(args, sort_keys=True, ensure_ascii=False)}"

"""Base abstractions and Pydantic input/output contracts for agent tools."""

from __future__ import annotations

import json
import time
from abc import ABC, abstractmethod
from typing import Any

from pydantic import BaseModel, Field, ValidationError

from utils.failure_injection import FailureInjector, InjectedFailureError


class ToolResult(BaseModel):
    """Structured, validated result returned by every tool execution."""

    tool_name: str
    success: bool
    data: dict[str, Any] = Field(default_factory=dict)
    error_type: str | None = None
    error_message: str | None = None
    retryable: bool = False
    duration_ms: int = 0

    def to_llm_message(self) -> str:
        """Serialize the tool outcome into concise JSON for the LLM."""
        payload: dict[str, Any] = {
            "tool_name": self.tool_name,
            "success": self.success,
        }
        if self.success:
            payload["data"] = self.data
        else:
            payload["error_type"] = self.error_type
            payload["error_message"] = self.error_message
            payload["retryable"] = self.retryable
        return json.dumps(payload, ensure_ascii=False)


class BaseTool(ABC):
    """Abstract base class enforcing strict input/output validation on tools."""

    name: str
    description: str
    input_model: type[BaseModel]
    output_model: type[BaseModel]

    def openai_schema(self) -> dict[str, Any]:
        """Generate an OpenAI-compatible function tool schema from `input_model`."""
        json_schema = self.input_model.model_json_schema()
        properties = json_schema.get("properties", {})
        # Remove Pydantic title metadata from properties for cleaner tool schemas
        cleaned_props: dict[str, Any] = {}
        for prop_name, prop_def in properties.items():
            cleaned = {k: v for k, v in prop_def.items() if k != "title"}
            cleaned_props[prop_name] = cleaned

        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": {
                    "type": "object",
                    "properties": cleaned_props,
                    "required": json_schema.get("required", []),
                    "additionalProperties": False,
                },
            },
        }

    def run(
        self,
        raw_args: dict[str, Any] | None,
        failure_injector: FailureInjector | None = None,
    ) -> ToolResult:
        """Validate inputs, check test-only failure injection, execute, and validate outputs."""
        start = time.perf_counter()

        if raw_args is None:
            raw_args = {}
        if not isinstance(raw_args, dict):
            return ToolResult(
                tool_name=self.name,
                success=False,
                error_type="validation_error",
                error_message="Tool arguments must be a JSON object.",
                retryable=False,
                duration_ms=self._elapsed_ms(start),
            )

        try:
            validated_input = self.input_model.model_validate(raw_args)
        except ValidationError as exc:
            return ToolResult(
                tool_name=self.name,
                success=False,
                error_type="validation_error",
                error_message=f"Invalid tool input: {exc.errors()[0]['msg']}",
                retryable=False,
                duration_ms=self._elapsed_ms(start),
            )

        if failure_injector is not None:
            try:
                failure_injector.maybe_trigger(self.name)
            except InjectedFailureError as exc:
                return ToolResult(
                    tool_name=self.name,
                    success=False,
                    error_type=exc.failure_type,
                    error_message=str(exc),
                    retryable=True,
                    duration_ms=self._elapsed_ms(start),
                )

        try:
            result = self._execute(validated_input)
        except Exception as exc:  # Defensive fallback; subclasses handle expected errors
            return ToolResult(
                tool_name=self.name,
                success=False,
                error_type="unexpected_error",
                error_message=f"Unexpected error in '{self.name}': {exc}",
                retryable=False,
                duration_ms=self._elapsed_ms(start),
            )

        result.duration_ms = self._elapsed_ms(start)

        if result.success:
            try:
                validated_output = self.output_model.model_validate(result.data)
                result.data = validated_output.model_dump()
            except ValidationError as exc:
                return ToolResult(
                    tool_name=self.name,
                    success=False,
                    error_type="invalid_response",
                    error_message=f"Tool output failed validation: {exc}",
                    retryable=True,
                    duration_ms=result.duration_ms,
                )

        return result

    @abstractmethod
    def _execute(self, validated_input: BaseModel) -> ToolResult:
        """Execute the underlying tool logic using validated inputs."""

    @staticmethod
    def _elapsed_ms(start: float) -> int:
        return int((time.perf_counter() - start) * 1000)

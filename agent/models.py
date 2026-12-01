"""Structured data models for plans, execution traces, errors, and final reports."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from pydantic import BaseModel, Field

from utils.logger import ExecutionLogEntry


class PlanStep(BaseModel):
    """Single step in the LLM-generated research plan."""

    step_number: int = Field(..., ge=1)
    description: str = Field(..., min_length=3)
    suggested_tool: str = Field(default="web_search")
    status: str = Field(default="pending")


class ResearchPlan(BaseModel):
    """Dynamic multi-step research plan created by the LLM before execution."""

    goal: str
    steps: list[PlanStep] = Field(..., min_length=1)
    created_at: str = Field(
        default_factory=lambda: datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    )

    def as_text_list(self) -> list[str]:
        """Format plan steps as readable strings."""
        return [
            f"{step.step_number}. {step.description} (suggested tool: {step.suggested_tool})"
            for step in self.steps
        ]


class ActionRecord(BaseModel):
    """Observable record of a single agent action or tool execution."""

    step_index: int
    action_type: str  # 'tool_call' | 'final_synthesis' | 'safety_stop'
    tool_name: str | None = None
    tool_input: dict[str, Any] = Field(default_factory=dict)
    observation: str
    success: bool
    duration_ms: int = 0


class ErrorRecoveryRecord(BaseModel):
    """Tracks a detected failure and any subsequent recovery action."""

    step_index: int
    component: str
    error_type: str
    error_message: str
    recovery_action: str
    recovered: bool = False


class StructuredReport(BaseModel):
    """Final structured research report satisfying all assignment sections."""

    user_goal: str
    plan: list[str]
    actions_performed: list[str]
    tools_used: list[str]
    key_findings: list[str]
    source_urls: list[str]
    errors_and_recovery_attempts: list[str]
    final_conclusion: str
    generated_at: str = Field(
        default_factory=lambda: datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    )
    metadata: dict[str, Any] = Field(default_factory=dict)

    def to_json(self, indent: int = 2) -> str:
        """Serialize the structured report to formatted JSON."""
        return json.dumps(self.model_dump(), indent=indent, ensure_ascii=False)

    def to_markdown(self) -> str:
        """Render the structured report as clean Markdown."""
        lines: list[str] = [
            "# Autonomous Web Research Report",
            "",
            f"**Generated:** {self.generated_at}",
            "",
            "## 1. User Goal",
            self.user_goal,
            "",
            "## 2. Plan",
        ]
        lines.extend(f"- {item}" for item in (self.plan or ["No plan recorded."]))

        lines.extend(["", "## 3. Actions Performed"])
        lines.extend(f"- {item}" for item in (self.actions_performed or ["No actions recorded."]))

        lines.extend(["", "## 4. Tools Used"])
        lines.extend(f"- `{tool}`" for tool in (self.tools_used or ["None"]))

        lines.extend(["", "## 5. Key Findings"])
        lines.extend(f"- {finding}" for finding in (self.key_findings or ["No findings produced."]))

        lines.extend(["", "## 6. Source URLs"])
        if self.source_urls:
            lines.extend(f"- {url}" for url in self.source_urls)
        else:
            lines.append("- No external source URLs verified.")

        lines.extend(["", "## 7. Errors and Recovery Attempts"])
        if self.errors_and_recovery_attempts:
            lines.extend(f"- {err}" for err in self.errors_and_recovery_attempts)
        else:
            lines.append("- None (all steps completed without tool or API errors).")

        lines.extend([
            "",
            "## 8. Final Conclusion",
            self.final_conclusion,
            "",
        ])
        return "\n".join(lines)


class AgentRunResult(BaseModel):
    """Complete output of an autonomous research agent run."""

    goal: str
    plan: ResearchPlan
    actions: list[ActionRecord]
    errors: list[ErrorRecoveryRecord]
    report: StructuredReport
    logs: list[dict[str, Any]] = Field(default_factory=list)
    steps_used: int = 0
    tool_calls_used: int = 0
    stopped_due_to_limit: bool = False
    completed_successfully: bool = True

    @staticmethod
    def serialize_logs(entries: list[ExecutionLogEntry]) -> list[dict[str, Any]]:
        """Convert ExecutionLogEntry objects into plain dicts."""
        return [entry.to_dict() for entry in entries]

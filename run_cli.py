"""Command-line entry point to run the Autonomous Web Research Agent and save transcripts."""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from agent import (
    AgentRunResult,
    AutonomousResearchAgent,
    LLMClientError,
    OpenAICompatibleLLMClient,
    PlanningError,
    save_report_artifacts,
)
from tools import build_default_tools
from utils import ExecutionLogStore, FailureInjector, FailureRule, load_config, setup_logger


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run the Autonomous Web Research Agent from CLI.")
    parser.add_argument("--goal", type=str, required=True, help="Natural-language research goal.")
    parser.add_argument(
        "--prefix",
        type=str,
        default="",
        help="Optional output filename prefix inside outputs/.",
    )
    parser.add_argument(
        "--inject-failure-target",
        type=str,
        default="",
        choices=["", "web_search", "webpage_reader", "llm"],
        help="TEST-ONLY: Component to inject a deliberate failure into.",
    )
    parser.add_argument(
        "--inject-failure-type",
        type=str,
        default="timeout",
        choices=["timeout", "http_error", "empty_results", "invalid_response", "llm_error"],
        help="TEST-ONLY: Type of failure to inject.",
    )
    parser.add_argument(
        "--inject-fail-count",
        type=int,
        default=1,
        help="TEST-ONLY: Number of failures before allowing recovery.",
    )
    return parser


def format_execution_transcript(
    result: AgentRunResult,
    model_name: str,
    base_url: str,
    log_lines: list[str],
    failure_injected: bool = False,
) -> str:
    """Build a complete Markdown execution transcript from a real AgentRunResult."""
    lines: list[str] = [
        "# Execution Transcript — Autonomous Web Research Agent",
        "",
        f"- **Generated:** {result.report.generated_at}",
        f"- **Model:** `{model_name}`",
        f"- **Endpoint:** `{base_url}`",
        f"- **Test-Only Failure Injection:** {'Enabled' if failure_injected else 'Disabled'}",
        f"- **Steps Used:** {result.steps_used}",
        f"- **Tool Calls Used:** {result.tool_calls_used}",
        "",
        "## 1. User Goal",
        result.goal,
        "",
        "## 2. LLM-Generated Plan (Before Execution)",
    ]
    lines.extend(f"- {step}" for step in result.plan.as_text_list())

    lines.extend(["", "## 3. Actual Tool Calls and Results"])
    for action in result.actions:
        if action.action_type == "tool_call":
            status = "SUCCESS" if action.success else "FAILED"
            args_json = json.dumps(action.tool_input, ensure_ascii=False)
            lines.append(
                f"- **Step {action.step_index}** | `{action.tool_name}` | `{status}` ({action.duration_ms}ms)"
            )
            lines.append(f"  - **Input:** `{args_json}`")
            lines.append(f"  - **Result:** {action.observation}")
        else:
            lines.append(
                f"- **Step {action.step_index}** | `{action.action_type}` | {action.observation}"
            )

    lines.extend(["", "## 4. Errors and Recovery Attempts"])
    if result.errors:
        for err in result.errors:
            lines.append(
                f"- **Step {err.step_index}** (`{err.component}` | `{err.error_type}`): "
                f"{err.error_message} — **Recovery:** {err.recovery_action} "
                f"(`recovered={err.recovered}`)"
            )
    else:
        lines.append("- None (no errors occurred during execution).")

    lines.extend(["", "## 5. Raw Execution Logs", "```text"])
    lines.extend(log_lines)
    lines.extend(["```", ""])
    return "\n".join(lines)


def main() -> int:
    args = build_parser().parse_args()
    config = load_config()

    log_store = ExecutionLogStore()
    logger = setup_logger("research_agent", level=config.log_level, log_store=log_store)

    failure_injector: FailureInjector | None = None
    if args.inject_failure_target:
        failure_injector = FailureInjector(
            enabled=True,
            rules=[
                FailureRule(
                    target=args.inject_failure_target,
                    failure_type=args.inject_failure_type,
                    fail_count=max(1, args.inject_fail_count),
                )
            ],
        )
        logger.warning(
            f"[TEST-ONLY FAILURE INJECTION] Enabled: target={args.inject_failure_target}, "
            f"type={args.inject_failure_type}, count={args.inject_fail_count}",
            extra={"stage": "failure_injection"},
        )

    def on_event(event: dict[str, Any]) -> None:
        if event.get("type") == "tool_executed":
            status = "SUCCESS" if event.get("success") else "FAILED"
            print(
                f"  [Step {event['step']}] {event['tool_name']} ({status}) "
                f"input={json.dumps(event['tool_input'], ensure_ascii=False)} -> {event['observation']}"
            )

    try:
        llm_client = OpenAICompatibleLLMClient(config=config, failure_injector=failure_injector)
        tools = build_default_tools(timeout_seconds=config.tool_timeout_seconds)
        agent = AutonomousResearchAgent(
            config=config,
            llm_client=llm_client,
            tools=tools,
            log_store=log_store,
            failure_injector=failure_injector,
            logger=logger,
        )

        print(f"\n=== RESEARCH GOAL ===\n{args.goal}\n")
        plan = agent.create_plan(args.goal)
        print("=== GENERATED PLAN (BEFORE EXECUTION) ===")
        for line in plan.as_text_list():
            print(f"  {line}")
        print("\n=== TOOL EXECUTION ===")

        result = agent.execute_plan(goal=args.goal, plan=plan, on_event=on_event)
    except (LLMClientError, PlanningError) as exc:
        print(f"\n[ERROR] {exc}")
        return 1

    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    prefix = args.prefix.strip() or f"cli_run_{stamp}"
    json_path, md_path = save_report_artifacts(result, config.outputs_dir, prefix=prefix)

    transcript_path = Path(config.outputs_dir) / f"{prefix}_transcript.md"
    transcript_text = format_execution_transcript(
        result=result,
        model_name=config.llm_model,
        base_url=config.llm_base_url,
        log_lines=log_store.format_lines(),
        failure_injected=bool(args.inject_failure_target),
    )
    transcript_path.write_text(transcript_text, encoding="utf-8")

    print("\n=== FINAL REPORT (MARKDOWN) ===")
    print(result.report.to_markdown())
    print(f"Saved JSON report: {json_path}")
    print(f"Saved Markdown report: {md_path}")
    print(f"Saved execution transcript: {transcript_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

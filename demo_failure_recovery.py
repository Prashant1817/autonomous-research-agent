"""Deliberate failure-injection and recovery demonstration script.

Runs with an explicit [TEST-ONLY FAILURE INJECTION] rule on `web_search`.
If a live LLM API key is configured in `.env`, it uses OpenAICompatibleLLMClient.
Otherwise, with `--allow-mock-llm`, it uses a clearly-labeled [TEST-ONLY MOCK LLM]
controller while still executing REAL live DuckDuckGo search and BeautifulSoup extraction.
"""

from __future__ import annotations

import argparse
import json
from typing import Any

from agent import (
    AutonomousResearchAgent,
    BaseLLMClient,
    LLMResponse,
    LLMToolCall,
    OpenAICompatibleLLMClient,
    save_report_artifacts,
)
from tools import build_default_tools
from utils import ExecutionLogStore, FailureInjector, FailureRule, load_config, setup_logger


class DemoMockLLMClient(BaseLLMClient):
    """[TEST-ONLY MOCK LLM] Drives real tools when no live LLM API key is set."""

    def __init__(self, goal: str) -> None:
        self.goal = goal
        self.step = 0

    def chat_completion(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        temperature: float = 0.2,
    ) -> LLMResponse:
        self.step += 1

        # Step 1: Planner response
        if self.step == 1:
            return LLMResponse(
                content=json.dumps(
                    {
                        "steps": [
                            {
                                "step_number": 1,
                                "description": "Search the web for official Python 3.13 release highlights",
                                "suggested_tool": "web_search",
                            },
                            {
                                "step_number": 2,
                                "description": "Extract readable content from the top official URL",
                                "suggested_tool": "webpage_reader",
                            },
                            {
                                "step_number": 3,
                                "description": "Summarize verified findings into a structured report",
                                "suggested_tool": "none",
                            },
                        ]
                    }
                )
            )

        # Step 2: Initial web_search (will trigger injected timeout)
        if self.step == 2:
            return LLMResponse(
                content="",
                tool_calls=[
                    LLMToolCall(
                        id="demo_call_1",
                        name="web_search",
                        arguments_raw='{"query": "Python 3.13 release features", "max_results": 3}',
                    )
                ],
            )

        # Step 3: Retry web_search after detecting timeout error returned to LLM
        if self.step == 3:
            return LLMResponse(
                content="",
                tool_calls=[
                    LLMToolCall(
                        id="demo_call_2",
                        name="web_search",
                        arguments_raw='{"query": "Python 3.13 release features", "max_results": 3}',
                    )
                ],
            )

        # Step 4: Inspect observed search URL from previous tool message and read webpage
        if self.step == 4:
            target_url = "https://docs.python.org/3.13/whatsnew/3.13.html"
            for msg in reversed(messages):
                if msg.get("role") == "tool" and msg.get("name") == "web_search":
                    try:
                        payload = json.loads(msg["content"])
                        results = payload.get("data", {}).get("results", [])
                        if results:
                            target_url = results[0]["url"]
                            break
                    except Exception:
                        pass
            return LLMResponse(
                content="",
                tool_calls=[
                    LLMToolCall(
                        id="demo_call_3",
                        name="webpage_reader",
                        arguments_raw=json.dumps({"url": target_url, "max_chars": 2500}),
                    )
                ],
            )

        # Step 5: Synthesize grounded report from real tool outputs
        observed_urls: list[str] = []
        extracted_snippet = ""
        for msg in messages:
            if msg.get("role") == "tool":
                try:
                    payload = json.loads(msg["content"])
                except Exception:
                    continue
                if payload.get("success") and msg.get("name") == "web_search":
                    for item in payload.get("data", {}).get("results", []):
                        if item.get("url") and item["url"] not in observed_urls:
                            observed_urls.append(item["url"])
                if payload.get("success") and msg.get("name") == "webpage_reader":
                    data = payload.get("data", {})
                    if data.get("final_url"):
                        observed_urls.insert(0, data["final_url"])
                    extracted_snippet = str(data.get("content", ""))[:350].replace("\n", " ")

        return LLMResponse(
            content=json.dumps(
                {
                    "key_findings": [
                        "[TEST-ONLY MOCK LLM SYNTHESIS] Live web_search initially failed due to injected timeout and recovered on retry.",
                        f"Live webpage_reader excerpt: {extracted_snippet}" if extracted_snippet else "Live search completed.",
                    ],
                    "source_urls": observed_urls[:3],
                    "final_conclusion": (
                        "[TEST-ONLY MOCK LLM DEMO] Demonstrated deliberate timeout injection on `web_search`, "
                        "error feedback to the LLM controller, successful retry recovery using live DuckDuckGo search, "
                        "and live BeautifulSoup webpage extraction."
                    ),
                }
            )
        )


def main() -> int:
    parser = argparse.ArgumentParser(description="Run deliberate failure & recovery demonstration.")
    parser.add_argument(
        "--allow-mock-llm",
        action="store_true",
        help="Use [TEST-ONLY MOCK LLM] if LLM_API_KEY is not configured (still uses live web tools).",
    )
    args = parser.parse_args()

    config = load_config()
    log_store = ExecutionLogStore()
    logger = setup_logger("failure_demo", level=config.log_level, log_store=log_store)

    injector = FailureInjector(
        enabled=True,
        rules=[
            FailureRule(
                target="web_search",
                failure_type="timeout",
                fail_count=1,
                message="Deliberate timeout injected on first web_search call.",
            )
        ],
    )

    goal = "Summarize key highlights from Python 3.13 official release notes."
    used_mock_llm = False

    if config.is_api_key_configured():
        llm_client: BaseLLMClient = OpenAICompatibleLLMClient(
            config=config, failure_injector=injector
        )
    elif args.allow_mock_llm:
        used_mock_llm = True
        logger.warning(
            "[TEST-ONLY MOCK LLM] No LLM_API_KEY configured; using DemoMockLLMClient with REAL web tools.",
            extra={"stage": "demo"},
        )
        llm_client = DemoMockLLMClient(goal=goal)
    else:
        print(
            "No LLM_API_KEY configured. Set it in `.env` or pass `--allow-mock-llm` "
            "to run the failure-recovery demo with live web tools."
        )
        return 1

    tools = build_default_tools(timeout_seconds=config.tool_timeout_seconds)
    agent = AutonomousResearchAgent(
        config=config,
        llm_client=llm_client,
        tools=tools,
        log_store=log_store,
        failure_injector=injector,
        logger=logger,
    )

    plan = agent.create_plan(goal)
    result = agent.execute_plan(goal=goal, plan=plan)

    prefix = "demo_failure_recovery"
    json_path, md_path = save_report_artifacts(result, config.outputs_dir, prefix=prefix)
    transcript_path = config.outputs_dir / f"{prefix}_transcript.txt"
    header = (
        "# [TEST-ONLY FAILURE INJECTION DEMO TRANSCRIPT]"
        + (" [TEST-ONLY MOCK LLM CONTROLLER + LIVE WEB TOOLS]\n" if used_mock_llm else " [LIVE LLM + LIVE WEB TOOLS]\n")
    )
    transcript_path.write_text(
        header + "\n".join(log_store.format_lines()) + "\n",
        encoding="utf-8",
    )

    print(result.report.to_markdown())
    print(f"Saved JSON: {json_path}")
    print(f"Saved Markdown: {md_path}")
    print(f"Saved Transcript: {transcript_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

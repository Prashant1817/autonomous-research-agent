"""Streamlit web interface for the Autonomous Web Research Agent."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

import streamlit as st

from agent import (
    AutonomousResearchAgent,
    LLMClientError,
    OpenAICompatibleLLMClient,
    PlanningError,
    save_report_artifacts,
)
from tools import build_default_tools
from utils import ExecutionLogStore, FailureInjector, FailureRule, load_config, setup_logger


st.set_page_config(
    page_title="Autonomous Web Research Agent",
    page_icon="🔎",
    layout="wide",
)


def _render_plan(plan_steps: list[dict[str, Any]]) -> None:
    for step in plan_steps:
        badge = f"`{step.get('suggested_tool', 'web_search')}`"
        st.markdown(f"**Step {step['step_number']}:** {step['description']} — Suggested tool: {badge}")


def _render_report(result_dict: dict[str, Any]) -> None:
    report = result_dict["report"]
    st.subheader("Final Structured Research Report")

    col1, col2, col3, col4 = st.columns(4)
    col1.metric("Steps Used", result_dict["steps_used"])
    col2.metric("Tool Calls", result_dict["tool_calls_used"])
    col3.metric("Errors Recorded", len(result_dict["errors"]))
    col4.metric("Safety Stop", "Yes" if result_dict["stopped_due_to_limit"] else "No")

    st.markdown("### 1. User Goal")
    st.write(report["user_goal"])

    st.markdown("### 2. Plan")
    for item in report["plan"]:
        st.markdown(f"- {item}")

    st.markdown("### 3. Actions Performed")
    for action in report["actions_performed"]:
        st.markdown(f"- {action}")

    st.markdown("### 4. Tools Used")
    if report["tools_used"]:
        st.write(", ".join(f"`{t}`" for t in report["tools_used"]))
    else:
        st.write("None")

    st.markdown("### 5. Key Findings")
    for finding in report["key_findings"]:
        st.markdown(f"- {finding}")

    st.markdown("### 6. Source URLs")
    if report["source_urls"]:
        for url in report["source_urls"]:
            st.markdown(f"- [{url}]({url})")
    else:
        st.write("No external source URLs verified.")

    st.markdown("### 7. Errors and Recovery Attempts")
    if report["errors_and_recovery_attempts"]:
        for err in report["errors_and_recovery_attempts"]:
            st.warning(err)
    else:
        st.success("No errors encountered during execution.")

    st.markdown("### 8. Final Conclusion")
    st.info(report["final_conclusion"])


def main() -> None:
    config = load_config()

    st.title("Autonomous Web Research Agent")
    st.caption(
        "Plan-and-execute research agent powered by live DuckDuckGo search, "
        "BeautifulSoup webpage extraction, and a safety-bounded LLM tool loop."
    )

    with st.sidebar:
        st.header("Configuration")
        key_ok = config.is_api_key_configured()
        st.markdown(f"**Model:** `{config.llm_model}`")
        st.markdown(f"**Endpoint:** `{config.llm_base_url}`")
        st.markdown(f"**API Key:** {'Configured' if key_ok else 'Missing (.env required)'}")

        st.divider()
        st.subheader("Safety & Retry Limits")
        max_steps = st.slider("Max Agent Steps", min_value=2, max_value=25, value=config.max_agent_steps)
        max_tool_calls = st.slider(
            "Max Tool Calls", min_value=2, max_value=30, value=config.max_tool_calls
        )
        max_retries = st.slider("Max Retries per Failure", min_value=0, max_value=5, value=config.max_retries)

        st.divider()
        st.subheader("Test-Only Failure Injection")
        st.caption("Disabled in normal execution. Enable only to demonstrate failure recovery.")
        enable_injection = st.checkbox("Enable Test-Only Failure Injection", value=False)
        inject_target = st.selectbox(
            "Target Component",
            options=["web_search", "webpage_reader"],
            disabled=not enable_injection,
        )
        inject_type = st.selectbox(
            "Injected Failure Type",
            options=["timeout", "http_error", "empty_results", "invalid_response"],
            disabled=not enable_injection,
        )
        inject_count = st.number_input(
            "Failures Before Recovery",
            min_value=1,
            max_value=4,
            value=1,
            disabled=not enable_injection,
        )

    if not key_ok:
        st.warning(
            "No LLM API key detected. Copy `.env.example` to `.env`, set `LLM_API_KEY` "
            "(and optionally `LLM_BASE_URL` / `LLM_MODEL`), then restart or refresh the app."
        )

    st.subheader("Research Goal")
    example_cols = st.columns(3)
    default_goal = st.session_state.get("goal_input", "")
    if example_cols[0].button("Example: Python 3.13 Features"):
        default_goal = (
            "Summarize the major new features and performance improvements introduced in Python 3.13, "
            "citing official documentation or release notes."
        )
        st.session_state["goal_input"] = default_goal
    if example_cols[1].button("Example: Compare FastAPI vs Flask"):
        default_goal = (
            "Compare FastAPI and Flask for building modern Python APIs in terms of performance, "
            "async support, validation, and ecosystem."
        )
        st.session_state["goal_input"] = default_goal
    if example_cols[2].button("Example: AI Agent Safety Best Practices"):
        default_goal = (
            "Research industry best practices for tool-calling safety, loop limits, and error recovery "
            "in autonomous LLM agents."
        )
        st.session_state["goal_input"] = default_goal

    goal = st.text_area(
        "Enter your natural-language research goal:",
        value=default_goal,
        height=100,
        placeholder="e.g., Compare the top open-source vector databases and summarize their trade-offs...",
    )

    run_clicked = st.button("Run Autonomous Research", type="primary", disabled=not goal.strip())

    if run_clicked:
        config.max_agent_steps = max_steps
        config.max_tool_calls = max_tool_calls
        config.max_retries = max_retries

        log_store = ExecutionLogStore()
        logger = setup_logger("research_agent", level=config.log_level, log_store=log_store)

        failure_injector: FailureInjector | None = None
        if enable_injection:
            failure_injector = FailureInjector(
                enabled=True,
                rules=[
                    FailureRule(
                        target=inject_target,
                        failure_type=inject_type,
                        fail_count=int(inject_count),
                    )
                ],
            )
            logger.warning(
                f"[TEST-ONLY FAILURE INJECTION] Enabled: target={inject_target}, "
                f"type={inject_type}, fail_count={int(inject_count)}",
                extra={"stage": "failure_injection"},
            )

        try:
            llm_client = OpenAICompatibleLLMClient(config=config, failure_injector=failure_injector)
        except LLMClientError as exc:
            st.error(str(exc))
            return

        tools = build_default_tools(timeout_seconds=config.tool_timeout_seconds)
        agent = AutonomousResearchAgent(
            config=config,
            llm_client=llm_client,
            tools=tools,
            log_store=log_store,
            failure_injector=failure_injector,
            logger=logger,
        )

        plan_container = st.container()
        actions_container = st.container()
        logs_container = st.container()

        with st.spinner("Generating research plan with LLM..."):
            try:
                plan = agent.create_plan(goal)
            except PlanningError as exc:
                st.error(f"Planning failed: {exc}")
                return

        with plan_container:
            st.subheader("1. Generated Research Plan (Displayed Before Execution)")
            _render_plan([s.model_dump() for s in plan.steps])

        with actions_container:
            st.subheader("2. Step-by-Step Execution Trace")
            action_placeholder = st.empty()

        with logs_container:
            st.subheader("3. Visible Execution Logs")
            logs_placeholder = st.empty()

        observed_events: list[str] = []

        def on_event(event: dict[str, Any]) -> None:
            etype = event.get("type")
            if etype == "tool_executed":
                status_icon = "OK" if event.get("success") else "FAILED"
                observed_events.append(
                    f"- **Step {event['step']}** | `{event['tool_name']}` ({status_icon}) "
                    f"| Input: `{event['tool_input']}` -> {event['observation']}"
                )
                action_placeholder.markdown("\n".join(observed_events))
            logs_placeholder.code("\n".join(log_store.format_lines()), language="text")

        with st.spinner("Executing research plan..."):
            result = agent.execute_plan(goal=goal, plan=plan, on_event=on_event)

        logs_placeholder.code("\n".join(log_store.format_lines()), language="text")

        timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        json_path, md_path = save_report_artifacts(
            result=result,
            outputs_dir=config.outputs_dir,
            prefix=f"report_{timestamp}",
        )

        st.session_state["last_result"] = result.model_dump()
        st.session_state["last_report_json"] = result.report.to_json()
        st.session_state["last_report_md"] = result.report.to_markdown()
        st.session_state["last_files"] = (str(json_path), str(md_path))

    if "last_result" in st.session_state:
        st.divider()
        _render_report(st.session_state["last_result"])

        dl1, dl2 = st.columns(2)
        dl1.download_button(
            label="Download Report (JSON)",
            data=st.session_state["last_report_json"],
            file_name="research_report.json",
            mime="application/json",
        )
        dl2.download_button(
            label="Download Report (Markdown)",
            data=st.session_state["last_report_md"],
            file_name="research_report.md",
            mime="text/markdown",
        )
        if "last_files" in st.session_state:
            j_path, m_path = st.session_state["last_files"]
            st.caption(f"Saved artifacts to `{j_path}` and `{m_path}`.")


if __name__ == "__main__":
    main()

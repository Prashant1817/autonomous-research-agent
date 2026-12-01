# System Architecture

## Overview

The **Autonomous Web Research Agent** uses a modular **Plan-and-Execute** architecture with a bounded, LLM-driven tool-calling loop. Every tool input and output is validated with Pydantic models, execution logs are captured without exposing private chain-of-thought, and all error conditions are fed back to the LLM for recovery decisions within strict retry and step limits.

## Mermaid Architecture Diagram

```mermaid
flowchart TD
    User["User (Streamlit UI / CLI)"] -->|"1. Natural-Language Goal"| Config["Config & Logger\n(utils/config.py, logger.py)"]
    Config --> Planner["Research Planner\n(agent/planner.py)"]
    Planner -->|"2. Planning Prompt"| LLM["OpenAI-Compatible LLM Client\n(agent/llm_client.py)"]
    LLM -->|"3. Validated JSON Plan"| PlanView["Display Plan Before Execution\n(app.py / run_cli.py)"]

    PlanView -->|"4. Start Bounded Loop"| Loop["Autonomous Agent Loop\n(agent/agent_loop.py)"]
    Loop -->|"5. Messages + Tool Schemas"| LLM
    LLM -->|"6a. Tool Call Request"| Executor["Tool Executor\n(agent/executor.py)"]
    LLM -->|"6b. Final JSON Synthesis"| Report["Structured Report Builder\n(agent/models.py)"]

    Executor -->|"Validate Args & Retry Budget"| Injector{"Test-Only Failure\nInjector Enabled?"}
    Injector -->|"No (Normal Mode)"| Tools["Validated Tools Registry"]
    Injector -->|"Yes (Test/Demo Only)"| SimErr["InjectedFailureError\n[TEST-ONLY FAILURE INJECTION]"]

    Tools --> Search["web_search\n(DuckDuckGo / ddgs)"]
    Tools --> Reader["webpage_reader\n(Requests + BeautifulSoup)"]
    Tools --> Calc["calculator\n(Safe AST Evaluator)"]

    Search -->|"ToolResult JSON"| Loop
    Reader -->|"ToolResult JSON"| Loop
    Calc -->|"ToolResult JSON"| Loop
    SimErr -->|"Structured Error ToolResult"| Loop

    Loop -->|"Step / Tool Limit Reached"| Fallback["Fallback Synthesis\n(No-Tools LLM Call)"]
    Fallback --> Report

    Report -->|"JSON & Markdown Artifacts"| Outputs["outputs/ Directory\n& UI Download"]
    Loop -->|"Sanitized Events"| Logs["Visible Execution Logs\n(ExecutionLogStore)"]
```

## Execution Lifecycle

1. **Configuration & Logging (`utils/config.py`, `utils/logger.py`)**: Loads `.env` parameters (`LLM_API_KEY`, `LLM_BASE_URL`, `LLM_MODEL`, safety limits) and attaches an `ExecutionLogStore` that redacts accidental secret patterns.
2. **Dynamic Planning (`agent/planner.py`)**: Sends the user's goal to the LLM and validates a 3–8 step JSON plan. The plan is rendered in the UI/CLI **before** tool execution starts.
3. **LLM-Driven Tool Loop (`agent/agent_loop.py`)**:
   - The LLM receives the plan, conversation history, and JSON schemas for `web_search`, `webpage_reader`, and `calculator`.
   - At each step (`steps_used < MAX_AGENT_STEPS`), the LLM either invokes a tool or produces the final JSON report.
   - `ToolExecutor` validates tool names, parses arguments, enforces `MAX_RETRIES` per unique `(tool_name, arguments)` pair, and executes the tool.
4. **Error Handling & Recovery (`agent/executor.py`, `utils/failure_injection.py`)**:
   - Timeouts, HTTP errors, empty search results, invalid responses, and validation errors are returned as structured `ToolResult(success=False, ...)` JSON to the LLM so it can retry, refine its query, switch URLs, or report failure.
   - An explicit, disabled-by-default `FailureInjector` enables repeatable failure-and-recovery verification in tests and demos.
5. **Structured Output (`agent/models.py`)**: Produces a `StructuredReport` containing all eight required sections and saves `.json` and `.md` artifacts under `outputs/`.

# Design Decisions and Limitations

## Key Design Decisions

### 1. Plan-Before-Execute Separation
The agent separates planning (`agent/planner.py`) from tool execution (`agent/agent_loop.py`). Generating and validating a structured JSON plan upfront lets the user inspect the intended research strategy before any network requests run, and gives the execution loop a clear step-by-step anchor without exposing raw model chain-of-thought.

### 2. Provider-Agnostic OpenAI-Compatible Client
Using the `openai` SDK with configurable `LLM_BASE_URL` and `LLM_MODEL` (`agent/llm_client.py`) allows the agent to run against OpenAI, Groq, OpenRouter, Gemini's OpenAI-compatible endpoint, or a local Ollama server without changing application code. Transient API failures (timeouts, rate limits, 5xx errors) trigger bounded exponential backoff, while authentication errors fail fast.

### 3. Strict Pydantic Contracts & Safe Tool Execution
Every tool inherits from `BaseTool` (`tools/base.py`), which enforces Pydantic validation on both inputs and outputs and automatically generates function-calling JSON schemas.
- **No arbitrary code execution:** `CalculatorTool` (`tools/calculator.py`) walks Python's `ast.parse(..., mode="eval")` tree using an explicit whitelist of numeric operators and safe math functions rather than `eval()` or `exec()`.
- **SSRF protection:** `WebpageReaderTool` (`tools/webpage_reader.py`) rejects non-HTTP(S) schemes and loopback/private/link-local IP addresses.
- **Verified URL grounding:** `AutonomousResearchAgent` tracks all URLs observed in real tool outputs and prioritizes verified URLs in the final report.

### 4. LLM-in-the-Loop Error Recovery with Retry Accounting
Rather than silently swallowing tool failures or looping indefinitely, `ToolExecutor` (`agent/executor.py`) returns structured error payloads (`error_type`, `error_message`, `retryable`, `retries_remaining`) directly to the LLM. The LLM decides whether to retry, rephrase an empty search query, try another URL, or stop and report the gap. Per-action retry budgets (`MAX_RETRIES`) plus global `MAX_AGENT_STEPS` and `MAX_TOOL_CALLS` caps guarantee termination.

### 5. Isolated Test-Only Failure Injection
`FailureInjector` (`utils/failure_injection.py`) is disabled by default and never triggers during normal runs. Enabling it explicitly in tests or the UI/CLI demo injects realistic `timeout`, `http_error`, `empty_results`, or `invalid_response` errors labeled `[TEST-ONLY FAILURE INJECTION]` so recovery behavior can be demonstrated deterministically.

---

## Current Limitations

1. **JavaScript-Rendered Pages:** `WebpageReaderTool` uses `requests` + `BeautifulSoup` and cannot execute client-side JavaScript on single-page apps or bypass bot-protected pages (e.g., Cloudflare challenges or paywalls), which return HTTP 403/503 errors.
2. **Search Provider Rate Limits:** Live DuckDuckGo queries via `ddgs` can occasionally be throttled under heavy bursts; configuring `MAX_RETRIES` and `TOOL_TIMEOUT_SECONDS` helps mitigate transient blocks.
3. **Context Window Truncation:** Extracted page text is truncated (`max_chars`, default `4000`, capped at `6000`) to keep prompts compact and control token costs, meaning very long documents are only partially read.
4. **Sequential Tool Execution:** Tools within a single research run execute sequentially in a synchronous loop rather than concurrently, prioritizing predictability and beginner readability over throughput.
5. **LLM JSON Compliance:** Smaller or local models may occasionally ignore tool-calling or JSON formatting instructions; the planner retries malformed JSON up to `MAX_RETRIES`, and the loop includes a single re-format prompt plus fallback synthesis.

---

## What I Would Do Differently With More Time

1. **Async Concurrent Tool Execution & Caching:** Execute independent `web_search` and `webpage_reader` calls concurrently with `asyncio`/`httpx` and cache fetched pages per run to cut latency and avoid duplicate network requests.
2. **Automated Evaluation Harness:** Add an LLM-as-judge or reference-claim benchmark suite to score plan quality, source faithfulness, and citation accuracy across diverse prompts automatically.
3. **Headless Browser Fallback for JS Pages:** Add an optional Playwright-based reader fallback when `BeautifulSoup` extracts empty text from JavaScript-rendered documentation pages.
4. **Adaptive Query Budgets:** Dynamically summarize long extracted pages before adding them to conversation history so multi-page runs stay well below `MAX_TOOL_CALLS` and model token limits.

# Autonomous Web Research Agent

A modular, beginner-friendly **Autonomous Web Research Agent** built in Python with Streamlit, DuckDuckGo live search (`ddgs`), `requests` + `BeautifulSoup`, Pydantic validation, structured logging, and Pytest.

Given a high-level natural-language research goal, the agent:
1. Dynamically generates a multi-step research plan using an LLM and displays it before execution.
2. Executes the plan step by step via an LLM-driven tool-calling loop (`web_search`, `webpage_reader`, `calculator`).
3. Detects and recovers from tool/API errors using structured error feedback and configurable retry limits.
4. Enforces strict step, tool-call, and input/output validation safety limits.
5. Produces a structured 8-section research report (UI, JSON, and Markdown) with visible execution logs.

---

## Project Structure

```text
autonomous_research_agent/
├── app.py                        # Streamlit web application
├── run_cli.py                    # CLI runner (saves reports + execution transcripts)
├── demo_failure_recovery.py      # Standalone failure-injection & recovery demo script
├── agent/
│   ├── __init__.py
│   ├── agent_loop.py             # Bounded autonomous loop & report builder
│   ├── executor.py               # Tool execution & per-action retry accounting
│   ├── llm_client.py             # OpenAI-compatible LLM client with backoff & error handling
│   ├── models.py                 # Pydantic schemas for Plan, Trace, Errors, StructuredReport
│   ├── planner.py                # LLM-based dynamic multi-step planner
│   └── prompts.py                # System prompts & JSON extraction helpers
├── tools/
│   ├── __init__.py
│   ├── base.py                   # BaseTool & ToolResult contracts (Pydantic I/O validation)
│   ├── web_search.py             # Live DuckDuckGo search tool
│   ├── webpage_reader.py         # Requests + BeautifulSoup text extraction (with SSRF guard)
│   └── calculator.py             # Safe AST-based math evaluator (no eval/exec)
├── utils/
│   ├── __init__.py
│   ├── config.py                 # Environment variable configuration with safe bounds
│   ├── failure_injection.py      # [TEST-ONLY] FailureInjector (disabled by default)
│   └── logger.py                 # Python logging + secret-redacting UI log store
├── tests/
│   ├── __init__.py
│   ├── test_tools.py             # Unit tests for all tools & error cases
│   ├── test_agent.py             # Agent loop, planner, and safety-limit tests
│   └── test_failure_recovery.py  # Deliberate failure-injection & recovery tests
├── outputs/                      # Saved reports and execution transcripts
├── docs/
│   ├── architecture.md           # System overview & Mermaid architecture diagram
│   └── writeup.md                # One-page design decisions and limitations write-up
├── .env.example                  # Sample environment config (no real secrets)
├── .gitignore
├── requirements.txt
└── README.md
```

---

## Installation (Windows / PowerShell)

1. **Clone or open the project folder:**
   ```powershell
   cd f:\autonomous_research_agent
   ```

2. **Create and activate a virtual environment (recommended):**
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   ```
   *(If PowerShell blocks `Activate.ps1`, run `Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass` first, or call `.\.venv\Scripts\python.exe` and `.\.venv\Scripts\streamlit.exe` directly without activating.)*

3. **Install dependencies:**
   ```powershell
   pip install -r requirements.txt
   ```

4. **Configure environment variables:**
   ```powershell
   Copy-Item .env.example .env
   ```
   Open `.env` and set your credentials (`LLM_API_KEY`, `LLM_BASE_URL`, `LLM_MODEL`). Compatible providers include OpenAI, Groq, OpenRouter, Gemini's OpenAI-compatible endpoint, or local Ollama.

   > **Security note:** Never commit `.env` or paste real API keys into source files. `.gitignore` already excludes `.env`.

---

## Usage

### Option 1: Streamlit Web UI (Recommended)
```powershell
streamlit run app.py
```
1. Enter a natural-language research goal (or click an example button).
2. Adjust safety limits (`Max Agent Steps`, `Max Tool Calls`, `Max Retries`) in the sidebar if desired.
3. Click **Run Autonomous Research**.
4. Review the **Generated Research Plan** displayed before execution, watch live tool actions and execution logs, and download the final report as JSON or Markdown.

### Option 2: Command-Line Interface
```powershell
python run_cli.py --goal "Compare FastAPI and Flask for modern Python APIs" --prefix fastapi_vs_flask
```
Artifacts are saved under `outputs/`:
- `outputs/<prefix>.json`
- `outputs/<prefix>.md`
- `outputs/<prefix>_transcript.txt`

### Option 3: Deliberate Failure & Recovery Demonstration
In the Streamlit sidebar, check **Enable Test-Only Failure Injection**, or run via CLI/demo script:
```powershell
python demo_failure_recovery.py
```
This script enables `[TEST-ONLY FAILURE INJECTION]` to inject a deliberate timeout on the first `web_search` call, executes a live DuckDuckGo search + BeautifulSoup extraction on recovery, and writes the real output report and transcript to `outputs/`.

---

## Running Tests

Run the full Pytest suite:
```powershell
pytest -v
```

---

## Documentation

- **Architecture Diagram (Mermaid):** [docs/architecture.md](docs/architecture.md)
- **Design Decisions & Limitations:** [docs/writeup.md](docs/writeup.md)

---

## Creating a GitHub Repository and Uploading This Project

1. **Verify no secrets are tracked:**
   Make sure `.env` is NOT staged (`git status` should never list `.env`).

2. **Initialize Git and create an initial commit:**
   ```powershell
   git init
   git add .
   git status
   git commit -m "Initial commit: Autonomous Web Research Agent"
   ```

3. **Create a new repository on GitHub:**
   - Go to https://github.com/new
   - Enter a repository name (e.g., `autonomous-research-agent`), choose Public or Private, and leave "Initialize with README" unchecked.

4. **Link the remote and push:**
   ```powershell
   git branch -M main
   git remote add origin https://github.com/<your-username>/autonomous-research-agent.git
   git push -u origin main
   ```
   *(If using GitHub CLI `gh`, you can instead run `gh repo create autonomous-research-agent --source=. --public --push`.)*

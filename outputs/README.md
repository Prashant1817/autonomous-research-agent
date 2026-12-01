# Generated Outputs & Sample Transcripts

All three required live-LLM sample runs (`gpt-6-luna` via `https://freemodel.in/v1`, combined with live DuckDuckGo search and live `requests` + `BeautifulSoup` extraction) are saved below:

## Live-LLM Sample Runs (Deliverables 7, 8 & 9)

1. **Sample Run 1 — Latest Developments in Python**
   - Transcript: [sample_1_python_developments_transcript.md](sample_1_python_developments_transcript.md)
   - Report (Markdown): [sample_1_python_developments.md](sample_1_python_developments.md)
   - Report (JSON): [sample_1_python_developments.json](sample_1_python_developments.json)

2. **Sample Run 2 — Compare FastAPI and Flask for a Beginner Building a REST API**
   - Transcript: [sample_2_fastapi_vs_flask_transcript.md](sample_2_fastapi_vs_flask_transcript.md)
   - Report (Markdown): [sample_2_fastapi_vs_flask.md](sample_2_fastapi_vs_flask.md)
   - Report (JSON): [sample_2_fastapi_vs_flask.json](sample_2_fastapi_vs_flask.json)

3. **Sample Run 3 — Deliberate Tool Failure & Live LLM Recovery**
   - Transcript: [sample_3_failure_recovery_transcript.md](sample_3_failure_recovery_transcript.md)
   - Report (Markdown): [sample_3_failure_recovery.md](sample_3_failure_recovery.md)
   - Report (JSON): [sample_3_failure_recovery.json](sample_3_failure_recovery.json)
   - *Note:* Run with `--inject-failure-target web_search --inject-failure-type timeout --inject-fail-count 1` (`[TEST-ONLY FAILURE INJECTION]`) to demonstrate failure detection, LLM error feedback, and recovery using live tools.

## Standalone Demo Artifacts
- `demo_failure_recovery.{json,md,_transcript.txt}` — Earlier standalone output from `python demo_failure_recovery.py --allow-mock-llm` (explicitly labeled `[TEST-ONLY MOCK LLM]` + `[TEST-ONLY FAILURE INJECTION]` with live web tools).

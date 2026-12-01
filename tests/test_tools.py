"""Unit tests for WebSearchTool, WebpageReaderTool, and CalculatorTool."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest
import requests
from ddgs.exceptions import DDGSException, TimeoutException

from tools.calculator import CalculatorTool
from tools.web_search import WebSearchTool
from tools.webpage_reader import WebpageReaderTool


class TestWebSearchTool:
    def test_rejects_short_query(self) -> None:
        tool = WebSearchTool()
        result = tool.run({"query": "a"})
        assert result.success is False
        assert result.error_type == "validation_error"
        assert result.retryable is False

    def test_returns_normalized_results(self, monkeypatch: pytest.MonkeyPatch) -> None:
        tool = WebSearchTool()
        monkeypatch.setattr(
            tool,
            "_perform_search",
            lambda query, max_results: [
                {
                    "title": "Python 3.13 Release",
                    "href": "https://docs.python.org/3.13/whatsnew/3.13.html",
                    "body": "Official release highlights for Python 3.13.",
                },
                {
                    "title": "Invalid URL skipped",
                    "href": "javascript:alert(1)",
                    "body": "Should be filtered out.",
                },
            ],
        )
        result = tool.run({"query": "Python 3.13 features", "max_results": 3})
        assert result.success is True
        assert result.data["result_count"] == 1
        assert result.data["results"][0]["url"] == "https://docs.python.org/3.13/whatsnew/3.13.html"

    def test_handles_empty_search_results(self, monkeypatch: pytest.MonkeyPatch) -> None:
        tool = WebSearchTool()
        monkeypatch.setattr(tool, "_perform_search", lambda query, max_results: [])
        result = tool.run({"query": "xyzzy nonexistent query 12345"})
        assert result.success is False
        assert result.error_type == "empty_results"
        assert result.retryable is True

    def test_handles_ddgs_no_results_exception(self, monkeypatch: pytest.MonkeyPatch) -> None:
        tool = WebSearchTool()

        def raise_no_results(query: str, max_results: int):
            raise DDGSException("No results found.")

        monkeypatch.setattr(tool, "_perform_search", raise_no_results)
        result = tool.run({"query": "xyzzy nonexistent query 12345"})
        assert result.success is False
        assert result.error_type == "empty_results"
        assert result.retryable is True

    def test_handles_timeout(self, monkeypatch: pytest.MonkeyPatch) -> None:
        tool = WebSearchTool(timeout_seconds=5.0)

        def raise_timeout(query: str, max_results: int):
            raise TimeoutException("Simulated timeout")

        monkeypatch.setattr(tool, "_perform_search", raise_timeout)
        result = tool.run({"query": "agentic AI"})
        assert result.success is False
        assert result.error_type == "timeout"
        assert result.retryable is True

    def test_handles_invalid_provider_response(self, monkeypatch: pytest.MonkeyPatch) -> None:
        tool = WebSearchTool()
        monkeypatch.setattr(tool, "_perform_search", lambda query, max_results: "not-a-list")
        result = tool.run({"query": "agentic AI"})
        assert result.success is False
        assert result.error_type == "invalid_response"


class TestWebpageReaderTool:
    def test_blocks_private_and_non_http_urls(self) -> None:
        tool = WebpageReaderTool()
        assert tool.run({"url": "file:///etc/passwd"}).error_type == "validation_error"
        assert tool.run({"url": "http://127.0.0.1:8080/admin"}).error_type == "validation_error"
        assert tool.run({"url": "http://localhost/secret"}).error_type == "validation_error"

    def test_extracts_clean_html_text(self, monkeypatch: pytest.MonkeyPatch) -> None:
        html = """
        <html>
          <head><title>Sample Docs</title><style>body{color:red;}</style></head>
          <body>
            <nav>Menu links</nav>
            <main>
              <h1>Agent Architecture</h1>
              <p>Agents use tools in a bounded loop.</p>
              <script>console.log("ignore me");</script>
            </main>
          </body>
        </html>
        """
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.url = "https://example.com/docs"
        mock_resp.headers = {"Content-Type": "text/html; charset=utf-8"}
        mock_resp.text = html

        monkeypatch.setattr(requests, "get", lambda *args, **kwargs: mock_resp)
        tool = WebpageReaderTool()
        result = tool.run({"url": "https://example.com/docs"})

        assert result.success is True
        assert result.data["title"] == "Sample Docs"
        assert "Agent Architecture" in result.data["content"]
        assert "console.log" not in result.data["content"]
        assert "Menu links" not in result.data["content"]

    def test_handles_http_errors_and_timeouts(self, monkeypatch: pytest.MonkeyPatch) -> None:
        mock_404 = MagicMock()
        mock_404.status_code = 404
        monkeypatch.setattr(requests, "get", lambda *args, **kwargs: mock_404)

        tool = WebpageReaderTool()
        res_404 = tool.run({"url": "https://example.com/missing"})
        assert res_404.success is False
        assert res_404.error_type == "http_error"
        assert res_404.retryable is False

        mock_503 = MagicMock()
        mock_503.status_code = 503
        monkeypatch.setattr(requests, "get", lambda *args, **kwargs: mock_503)
        res_503 = tool.run({"url": "https://example.com/busy"})
        assert res_503.success is False
        assert res_503.retryable is True

        def raise_timeout(*args, **kwargs):
            raise requests.Timeout("Read timed out")

        monkeypatch.setattr(requests, "get", raise_timeout)
        res_timeout = tool.run({"url": "https://example.com/slow"})
        assert res_timeout.success is False
        assert res_timeout.error_type == "timeout"

    def test_rejects_non_text_content_type(self, monkeypatch: pytest.MonkeyPatch) -> None:
        mock_pdf = MagicMock()
        mock_pdf.status_code = 200
        mock_pdf.headers = {"Content-Type": "application/pdf"}
        monkeypatch.setattr(requests, "get", lambda *args, **kwargs: mock_pdf)

        tool = WebpageReaderTool()
        result = tool.run({"url": "https://example.com/paper.pdf"})
        assert result.success is False
        assert result.error_type == "invalid_response"


class TestCalculatorTool:
    def test_evaluates_valid_math(self) -> None:
        tool = CalculatorTool()
        res = tool.run({"expression": "(150 - 100) / 100 * 100 + sqrt(16)"})
        assert res.success is True
        assert res.data["result"] == pytest.approx(54.0)

    def test_rejects_unsafe_code_execution(self) -> None:
        tool = CalculatorTool()
        for expr in [
            "__import__('os').system('echo hacked')",
            "open('secret.txt').read()",
            "2 ** 5000",
        ]:
            res = tool.run({"expression": expr})
            assert res.success is False
            assert res.error_type == "validation_error"

    def test_rejects_division_by_zero(self) -> None:
        tool = CalculatorTool()
        res = tool.run({"expression": "10 / 0"})
        assert res.success is False
        assert res.error_type == "validation_error"

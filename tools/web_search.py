"""Live web search tool backed by DuckDuckGo (ddgs)."""

from __future__ import annotations

import socket
from typing import Any
from urllib.parse import urlparse

import requests
from ddgs import DDGS
from ddgs.exceptions import DDGSException, RatelimitException, TimeoutException
from pydantic import BaseModel, Field, field_validator

from tools.base import BaseTool, ToolResult


class WebSearchInput(BaseModel):
    """Validated input schema for web search."""

    query: str = Field(..., min_length=2, max_length=300, description="Search query string.")
    max_results: int = Field(
        default=5,
        ge=1,
        le=10,
        description="Maximum number of search results to return (1-10).",
    )

    @field_validator("query")
    @classmethod
    def strip_and_validate_query(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) < 2:
            raise ValueError("Search query must contain at least 2 non-whitespace characters.")
        return cleaned


class SearchResultItem(BaseModel):
    """A single normalized search result item."""

    title: str
    url: str
    snippet: str


class WebSearchOutput(BaseModel):
    """Validated output schema for web search."""

    query: str
    result_count: int
    results: list[SearchResultItem]


def _is_valid_http_url(url: str) -> bool:
    try:
        parsed = urlparse(url)
        return parsed.scheme in {"http", "https"} and bool(parsed.netloc)
    except Exception:
        return False


class WebSearchTool(BaseTool):
    """Search the live web using DuckDuckGo and return structured URLs and snippets."""

    name = "web_search"
    description = (
        "Search the live web using DuckDuckGo to find relevant webpages, articles, "
        "documentation, and source URLs for a query."
    )
    input_model = WebSearchInput
    output_model = WebSearchOutput

    def __init__(self, timeout_seconds: float = 15.0) -> None:
        self.timeout_seconds = timeout_seconds

    def _execute(self, validated_input: WebSearchInput) -> ToolResult:
        try:
            raw_results = self._perform_search(
                query=validated_input.query,
                max_results=validated_input.max_results,
            )
        except (TimeoutException, TimeoutError, socket.timeout) as exc:
            return ToolResult(
                tool_name=self.name,
                success=False,
                error_type="timeout",
                error_message=f"Web search timed out after {self.timeout_seconds}s: {exc}",
                retryable=True,
            )
        except (RatelimitException, requests.exceptions.RequestException) as exc:
            return ToolResult(
                tool_name=self.name,
                success=False,
                error_type="http_error",
                error_message=f"Web search HTTP/rate-limit error: {exc}",
                retryable=True,
            )
        except DDGSException as exc:
            msg_lower = str(exc).lower()
            if "no results" in msg_lower:
                return ToolResult(
                    tool_name=self.name,
                    success=False,
                    error_type="empty_results",
                    error_message=(
                        f"No web search results found for query '{validated_input.query}'. "
                        "Try broadening or rephrasing the search query."
                    ),
                    retryable=True,
                )
            return ToolResult(
                tool_name=self.name,
                success=False,
                error_type="http_error",
                error_message=f"DuckDuckGo search error: {exc}",
                retryable=True,
            )
        except Exception as exc:
            return ToolResult(
                tool_name=self.name,
                success=False,
                error_type="invalid_response",
                error_message=f"Unexpected search provider response: {exc}",
                retryable=True,
            )

        if not isinstance(raw_results, list):
            return ToolResult(
                tool_name=self.name,
                success=False,
                error_type="invalid_response",
                error_message="Search provider returned a non-list response.",
                retryable=True,
            )

        normalized: list[dict[str, str]] = []
        for item in raw_results:
            if not isinstance(item, dict):
                continue
            url = str(item.get("href") or item.get("url") or "").strip()
            title = str(item.get("title") or "").strip()
            snippet = str(item.get("body") or item.get("snippet") or "").strip()
            if not url or not _is_valid_http_url(url):
                continue
            normalized.append(
                {
                    "title": title or url,
                    "url": url,
                    "snippet": snippet or "No snippet available.",
                }
            )

        if not normalized:
            return ToolResult(
                tool_name=self.name,
                success=False,
                error_type="empty_results",
                error_message=(
                    f"No valid web search results found for query '{validated_input.query}'. "
                    "Try broadening or rephrasing the search query."
                ),
                retryable=True,
            )

        return ToolResult(
            tool_name=self.name,
            success=True,
            data={
                "query": validated_input.query,
                "result_count": len(normalized),
                "results": normalized,
            },
        )

    def _perform_search(self, query: str, max_results: int) -> list[dict[str, Any]]:
        """Execute live DuckDuckGo text search (isolated method for easy unit testing)."""
        ddgs = DDGS(timeout=int(self.timeout_seconds))
        results = ddgs.text(query, max_results=max_results)
        return list(results) if results is not None else []

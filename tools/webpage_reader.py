"""Webpage content extraction tool using Requests and BeautifulSoup."""

from __future__ import annotations

import ipaddress
import re
from urllib.parse import urlparse

import requests
from bs4 import BeautifulSoup
from pydantic import BaseModel, Field, field_validator

from tools.base import BaseTool, ToolResult


_DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/128.0.0.0 Safari/537.36"
)


def _is_blocked_host(hostname: str | None) -> bool:
    """Prevent SSRF against loopback, private, or link-local addresses."""
    if not hostname:
        return True
    lower = hostname.lower()
    if lower in {"localhost", "127.0.0.1", "::1", "0.0.0.0"}:
        return True
    try:
        ip = ipaddress.ip_address(lower)
        return ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved
    except ValueError:
        return False


class WebpageReaderInput(BaseModel):
    """Validated input schema for webpage content extraction."""

    url: str = Field(..., min_length=10, max_length=2000, description="Public HTTP/HTTPS URL to read.")
    max_chars: int = Field(
        default=4000,
        ge=500,
        le=6000,
        description="Maximum number of extracted text characters to return.",
    )

    @field_validator("url")
    @classmethod
    def validate_url(cls, value: str) -> str:
        cleaned = value.strip()
        parsed = urlparse(cleaned)
        if parsed.scheme not in {"http", "https"}:
            raise ValueError("URL must start with http:// or https://.")
        if not parsed.netloc:
            raise ValueError("URL must include a valid domain host.")
        if _is_blocked_host(parsed.hostname):
            raise ValueError("Access to local or private network hosts is not permitted.")
        return cleaned


class WebpageReaderOutput(BaseModel):
    """Validated output schema for webpage content extraction."""

    url: str
    final_url: str
    status_code: int
    title: str
    content: str
    content_length: int


class WebpageReaderTool(BaseTool):
    """Fetch a webpage via HTTP and extract clean readable text using BeautifulSoup."""

    name = "webpage_reader"
    description = (
        "Fetch a public webpage URL and extract its title and main readable text content. "
        "Use this after web_search to read primary sources in detail."
    )
    input_model = WebpageReaderInput
    output_model = WebpageReaderOutput

    def __init__(self, timeout_seconds: float = 15.0) -> None:
        self.timeout_seconds = timeout_seconds

    def _execute(self, validated_input: WebpageReaderInput) -> ToolResult:
        headers = {
            "User-Agent": _DEFAULT_USER_AGENT,
            "Accept": "text/html,application/xhtml+xml,text/plain;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
        }

        try:
            response = requests.get(
                validated_input.url,
                headers=headers,
                timeout=self.timeout_seconds,
                allow_redirects=True,
            )
        except requests.Timeout as exc:
            return ToolResult(
                tool_name=self.name,
                success=False,
                error_type="timeout",
                error_message=f"Request timed out after {self.timeout_seconds}s for {validated_input.url}: {exc}",
                retryable=True,
            )
        except requests.RequestException as exc:
            return ToolResult(
                tool_name=self.name,
                success=False,
                error_type="http_error",
                error_message=f"HTTP request failed for {validated_input.url}: {exc}",
                retryable=True,
            )

        if response.status_code >= 400:
            retryable = response.status_code == 429 or response.status_code >= 500
            return ToolResult(
                tool_name=self.name,
                success=False,
                error_type="http_error",
                error_message=(
                    f"HTTP {response.status_code} returned when fetching {validated_input.url}."
                ),
                retryable=retryable,
            )

        content_type = (response.headers.get("Content-Type") or "").lower()
        if content_type and not any(
            allowed in content_type for allowed in ("text/html", "application/xhtml", "text/plain")
        ):
            return ToolResult(
                tool_name=self.name,
                success=False,
                error_type="invalid_response",
                error_message=(
                    f"Unsupported Content-Type '{content_type}' at {validated_input.url}. "
                    "Only HTML and plain-text pages can be extracted."
                ),
                retryable=False,
            )

        if not response.encoding or response.encoding.lower() == "iso-8859-1":
            response.encoding = response.apparent_encoding or "utf-8"

        raw_text = response.text or ""
        if not raw_text.strip():
            return ToolResult(
                tool_name=self.name,
                success=False,
                error_type="invalid_response",
                error_message=f"Empty response body returned from {validated_input.url}.",
                retryable=True,
            )

        title, extracted = self._extract_readable_text(
            raw_text,
            is_plain_text="text/plain" in content_type,
            max_chars=validated_input.max_chars,
        )

        if not extracted:
            return ToolResult(
                tool_name=self.name,
                success=False,
                error_type="invalid_response",
                error_message=f"No readable text could be extracted from {validated_input.url}.",
                retryable=False,
            )

        return ToolResult(
            tool_name=self.name,
            success=True,
            data={
                "url": validated_input.url,
                "final_url": str(response.url),
                "status_code": response.status_code,
                "title": title,
                "content": extracted,
                "content_length": len(extracted),
            },
        )

    @staticmethod
    def _extract_readable_text(
        raw_html: str,
        is_plain_text: bool = False,
        max_chars: int = 6000,
    ) -> tuple[str, str]:
        """Parse HTML with BeautifulSoup and return `(title, clean_text)`."""
        if is_plain_text:
            cleaned = re.sub(r"\s+", " ", raw_html).strip()
            return "Plain Text Document", cleaned[:max_chars]

        soup = BeautifulSoup(raw_html, "html.parser")
        title = ""
        if soup.title and soup.title.string:
            title = soup.title.string.strip()

        for tag in soup(["script", "style", "noscript", "svg", "iframe", "nav", "footer"]):
            tag.decompose()

        main_container = soup.find("main") or soup.find("article") or soup.body or soup
        text = main_container.get_text(separator="\n")
        lines = [re.sub(r"\s+", " ", line).strip() for line in text.splitlines()]
        non_empty_lines = [line for line in lines if line]
        joined = "\n".join(non_empty_lines)

        if len(joined) > max_chars:
            joined = joined[:max_chars].rstrip() + "\n...[truncated]"

        return title or "Untitled Page", joined

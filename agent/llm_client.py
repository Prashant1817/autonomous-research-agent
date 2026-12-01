"""LLM client abstraction with OpenAI-compatible tool calling, retries, and error handling."""

from __future__ import annotations

import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

from openai import (
    APIConnectionError,
    APIStatusError,
    APITimeoutError,
    AuthenticationError,
    OpenAI,
    RateLimitError,
)

from utils.config import AgentConfig
from utils.failure_injection import FailureInjector, InjectedFailureError


@dataclass(slots=True)
class LLMToolCall:
    """Normalized tool call requested by the LLM."""

    id: str
    name: str
    arguments_raw: str


@dataclass(slots=True)
class LLMResponse:
    """Normalized LLM completion response."""

    content: str
    tool_calls: list[LLMToolCall] = field(default_factory=list)
    model: str = ""
    finish_reason: str = ""


class LLMClientError(RuntimeError):
    """Raised when an LLM API call fails after configured retries."""

    def __init__(self, message: str, error_type: str = "llm_error", retryable: bool = False) -> None:
        self.error_type = error_type
        self.retryable = retryable
        super().__init__(message)


class BaseLLMClient(ABC):
    """Interface for LLM backends (live API or test mock)."""

    @abstractmethod
    def chat_completion(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        temperature: float = 0.2,
    ) -> LLMResponse:
        """Send messages and optional tool schemas to the LLM and return LLMResponse."""


class OpenAICompatibleLLMClient(BaseLLMClient):
    """OpenAI SDK client compatible with OpenAI, Groq, OpenRouter, Gemini OpenAI endpoint, and Ollama."""

    def __init__(
        self,
        config: AgentConfig,
        failure_injector: FailureInjector | None = None,
    ) -> None:
        if not config.is_api_key_configured():
            raise LLMClientError(
                "LLM API key is not configured. Copy `.env.example` to `.env` and set LLM_API_KEY.",
                error_type="auth_error",
                retryable=False,
            )

        api_key = config.llm_api_key or "ollama"
        self.config = config
        self.failure_injector = failure_injector
        self._client = OpenAI(
            api_key=api_key,
            base_url=config.llm_base_url,
            timeout=config.llm_timeout_seconds,
        )

    def chat_completion(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        temperature: float = 0.2,
    ) -> LLMResponse:
        max_attempts = max(1, self.config.max_retries + 1)
        last_error: LLMClientError | None = None

        for attempt in range(1, max_attempts + 1):
            try:
                if self.failure_injector is not None:
                    self.failure_injector.maybe_trigger("llm")

                kwargs: dict[str, Any] = {
                    "model": self.config.llm_model,
                    "messages": messages,
                    "temperature": temperature,
                }
                if tools:
                    kwargs["tools"] = tools
                    kwargs["tool_choice"] = "auto"

                completion = self._client.chat.completions.create(**kwargs)
                return self._parse_completion(completion)

            except InjectedFailureError as exc:
                last_error = LLMClientError(str(exc), error_type=exc.failure_type, retryable=True)
            except AuthenticationError as exc:
                raise LLMClientError(
                    f"LLM authentication failed (check LLM_API_KEY): {exc}",
                    error_type="auth_error",
                    retryable=False,
                ) from exc
            except APITimeoutError as exc:
                last_error = LLMClientError(
                    f"LLM request timed out after {self.config.llm_timeout_seconds}s: {exc}",
                    error_type="timeout",
                    retryable=True,
                )
            except RateLimitError as exc:
                last_error = LLMClientError(
                    f"LLM rate limit exceeded: {exc}",
                    error_type="http_error",
                    retryable=True,
                )
            except APIConnectionError as exc:
                last_error = LLMClientError(
                    f"LLM network connection error: {exc}",
                    error_type="http_error",
                    retryable=True,
                )
            except APIStatusError as exc:
                retryable = exc.status_code == 429 or exc.status_code >= 500
                last_error = LLMClientError(
                    f"LLM API returned HTTP {exc.status_code}: {exc.message}",
                    error_type="http_error",
                    retryable=retryable,
                )
                if not retryable:
                    raise last_error from exc
            except LLMClientError as exc:
                last_error = exc
                if not exc.retryable:
                    raise
            except Exception as exc:
                last_error = LLMClientError(
                    f"Unexpected LLM client failure: {exc}",
                    error_type="invalid_response",
                    retryable=True,
                )

            if attempt < max_attempts and last_error.retryable:
                time.sleep(min(2 ** (attempt - 1), 4))
            else:
                break

        assert last_error is not None
        raise last_error

    @staticmethod
    def _parse_completion(completion: Any) -> LLMResponse:
        choices = getattr(completion, "choices", None)
        if not choices:
            raise LLMClientError(
                "LLM API returned an empty choices list.",
                error_type="invalid_response",
                retryable=True,
            )

        choice = choices[0]
        message = getattr(choice, "message", None)
        if message is None:
            raise LLMClientError(
                "LLM API response is missing the message object.",
                error_type="invalid_response",
                retryable=True,
            )

        content = (getattr(message, "content", None) or "").strip()
        raw_tool_calls = getattr(message, "tool_calls", None) or []
        parsed_tool_calls: list[LLMToolCall] = []

        for idx, tc in enumerate(raw_tool_calls):
            fn = getattr(tc, "function", None)
            if fn is None:
                continue
            parsed_tool_calls.append(
                LLMToolCall(
                    id=str(getattr(tc, "id", None) or f"call_{idx}"),
                    name=str(getattr(fn, "name", "")).strip(),
                    arguments_raw=str(getattr(fn, "arguments", "{}") or "{}"),
                )
            )

        if not content and not parsed_tool_calls:
            raise LLMClientError(
                "LLM returned neither text content nor tool calls.",
                error_type="invalid_response",
                retryable=True,
            )

        return LLMResponse(
            content=content,
            tool_calls=parsed_tool_calls,
            model=str(getattr(completion, "model", "")),
            finish_reason=str(getattr(choice, "finish_reason", "")),
        )

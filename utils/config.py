"""Configuration management using environment variables with safe bounds."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from dotenv import load_dotenv


def _parse_bounded_int(
    raw_value: str | None,
    default: int,
    minimum: int,
    maximum: int,
) -> int:
    """Parse an integer from env string and clamp it to [minimum, maximum]."""
    if raw_value is None or not raw_value.strip():
        return default
    try:
        parsed = int(raw_value.strip())
    except ValueError:
        return default
    return max(minimum, min(maximum, parsed))


def _parse_bounded_float(
    raw_value: str | None,
    default: float,
    minimum: float,
    maximum: float,
) -> float:
    """Parse a float from env string and clamp it to [minimum, maximum]."""
    if raw_value is None or not raw_value.strip():
        return default
    try:
        parsed = float(raw_value.strip())
    except ValueError:
        return default
    return max(minimum, min(maximum, parsed))


@dataclass(slots=True)
class AgentConfig:
    """Runtime configuration for the Autonomous Web Research Agent."""

    llm_api_key: str = ""
    llm_base_url: str = "https://api.openai.com/v1"
    llm_model: str = "gpt-4o-mini"
    max_agent_steps: int = 12
    max_tool_calls: int = 20
    max_retries: int = 2
    llm_timeout_seconds: float = 90.0
    tool_timeout_seconds: float = 15.0
    log_level: str = "INFO"
    outputs_dir: Path = field(default_factory=lambda: Path("outputs"))

    def is_api_key_configured(self) -> bool:
        """Return True when a non-placeholder API key is present or local Ollama is used."""
        placeholder_values = {
            "",
            "your_api_key_here",
            "sk-your-key-here",
            "changeme",
        }
        if self.llm_api_key.strip().lower() not in placeholder_values:
            return True
        # Local OpenAI-compatible servers (e.g., Ollama) often work with a dummy key
        if "localhost" in self.llm_base_url or "127.0.0.1" in self.llm_base_url:
            return True
        return False


def load_config(env_file: str | Path | None = None, override: bool = False) -> AgentConfig:
    """Load configuration from `.env` and process environment variables."""
    if env_file is not None:
        load_dotenv(dotenv_path=env_file, override=override)
    else:
        load_dotenv(override=override)

    api_key = (
        os.getenv("LLM_API_KEY")
        or os.getenv("OPENAI_API_KEY")
        or ""
    ).strip()

    base_url = (
        os.getenv("LLM_BASE_URL")
        or os.getenv("OPENAI_BASE_URL")
        or "https://api.openai.com/v1"
    ).strip()

    model = (
        os.getenv("LLM_MODEL")
        or os.getenv("OPENAI_MODEL")
        or "gpt-4o-mini"
    ).strip()

    log_level = (os.getenv("LOG_LEVEL") or "INFO").strip().upper()
    if log_level not in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
        log_level = "INFO"

    outputs_dir = Path(os.getenv("OUTPUTS_DIR", "outputs"))

    return AgentConfig(
        llm_api_key=api_key,
        llm_base_url=base_url,
        llm_model=model,
        max_agent_steps=_parse_bounded_int(os.getenv("MAX_AGENT_STEPS"), 12, 1, 30),
        max_tool_calls=_parse_bounded_int(os.getenv("MAX_TOOL_CALLS"), 20, 1, 40),
        max_retries=_parse_bounded_int(os.getenv("MAX_RETRIES"), 2, 0, 5),
        llm_timeout_seconds=_parse_bounded_float(os.getenv("LLM_TIMEOUT_SECONDS"), 90.0, 5.0, 180.0),
        tool_timeout_seconds=_parse_bounded_float(os.getenv("TOOL_TIMEOUT_SECONDS"), 15.0, 2.0, 60.0),
        log_level=log_level,
        outputs_dir=outputs_dir,
    )

"""Dynamic LLM-powered research planner."""

from __future__ import annotations

import json
import logging

from pydantic import ValidationError

from agent.llm_client import BaseLLMClient, LLMClientError
from agent.models import PlanStep, ResearchPlan
from agent.prompts import PLANNER_SYSTEM_PROMPT, extract_json_object


_ALLOWED_SUGGESTED_TOOLS = {"web_search", "webpage_reader", "calculator", "none"}


class PlanningError(RuntimeError):
    """Raised when the planner cannot produce a valid multi-step plan."""


class ResearchPlanner:
    """Uses an LLM to convert a natural-language research goal into a structured plan."""

    def __init__(
        self,
        llm_client: BaseLLMClient,
        logger: logging.Logger | None = None,
        max_retries: int = 2,
    ) -> None:
        self.llm_client = llm_client
        self.logger = logger or logging.getLogger("research_agent")
        self.max_retries = max_retries

    def create_plan(self, goal: str) -> ResearchPlan:
        """Generate and validate a multi-step ResearchPlan for `goal`."""
        cleaned_goal = goal.strip()
        if len(cleaned_goal) < 5:
            raise PlanningError("Research goal must be at least 5 characters long.")

        self.logger.info(
            "Creating research plan for goal.",
            extra={"stage": "planner", "details": {"goal": cleaned_goal}},
        )

        messages = [
            {"role": "system", "content": PLANNER_SYSTEM_PROMPT},
            {"role": "user", "content": f"Research Goal: {cleaned_goal}"},
        ]

        last_error: Exception | None = None
        attempts = max(1, self.max_retries + 1)

        for attempt in range(1, attempts + 1):
            try:
                response = self.llm_client.chat_completion(messages=messages, tools=None)
                parsed = extract_json_object(response.content)
                raw_steps = parsed.get("steps")
                if not isinstance(raw_steps, list) or not raw_steps:
                    raise ValueError("Planner JSON must contain a non-empty 'steps' list.")

                steps: list[PlanStep] = []
                for idx, item in enumerate(raw_steps[:8], start=1):
                    if not isinstance(item, dict):
                        raise ValueError("Each plan step must be a JSON object.")
                    desc = str(item.get("description") or "").strip()
                    suggested = str(item.get("suggested_tool") or "web_search").strip().lower()
                    if suggested not in _ALLOWED_SUGGESTED_TOOLS:
                        suggested = "web_search"
                    steps.append(
                        PlanStep(
                            step_number=idx,
                            description=desc,
                            suggested_tool=suggested,
                            status="pending",
                        )
                    )

                plan = ResearchPlan(goal=cleaned_goal, steps=steps)
                self.logger.info(
                    f"Generated {len(plan.steps)}-step research plan.",
                    extra={"stage": "planner", "details": {"step_count": len(plan.steps)}},
                )
                return plan

            except LLMClientError as exc:
                self.logger.error(
                    f"LLM API error during planning: {exc}",
                    extra={"stage": "planner"},
                )
                raise PlanningError(f"LLM API failure while creating plan: {exc}") from exc
            except (json.JSONDecodeError, ValueError, ValidationError) as exc:
                last_error = exc
                self.logger.warning(
                    f"Invalid plan JSON from LLM (attempt {attempt}/{attempts}): {exc}",
                    extra={"stage": "planner"},
                )
                messages.append(
                    {
                        "role": "user",
                        "content": (
                            f"Your previous output was invalid ({exc}). "
                            "Return ONLY valid JSON with a 'steps' array."
                        ),
                    }
                )

        raise PlanningError(
            f"Failed to generate a valid research plan after {attempts} attempts: {last_error}"
        )

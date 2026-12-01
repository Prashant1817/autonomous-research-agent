"""Test-only failure injection mechanism for demonstrating failure detection & recovery.

WARNING: This module is strictly for automated tests and explicit failure-recovery
demonstrations. In normal agent execution, FailureInjector is disabled by default.
"""

from __future__ import annotations

from dataclasses import dataclass, field


VALID_FAILURE_TYPES = {
    "timeout",
    "http_error",
    "invalid_response",
    "empty_results",
    "llm_error",
}


@dataclass(slots=True)
class FailureRule:
    """Defines a deliberate, test-only failure to inject for a given target."""

    target: str  # Tool name (e.g. 'web_search', 'webpage_reader') or 'llm'
    failure_type: str
    fail_count: int = 1
    message: str = ""
    _triggered_count: int = field(default=0, init=False, repr=False)

    def __post_init__(self) -> None:
        if self.failure_type not in VALID_FAILURE_TYPES:
            raise ValueError(
                f"Unsupported failure_type '{self.failure_type}'. "
                f"Must be one of {sorted(VALID_FAILURE_TYPES)}."
            )
        if self.fail_count < 1:
            raise ValueError("fail_count must be >= 1.")


class InjectedFailureError(RuntimeError):
    """Exception raised when a test-only FailureInjector rule triggers."""

    def __init__(self, target: str, failure_type: str, message: str) -> None:
        self.target = target
        self.failure_type = failure_type
        super().__init__(message)


class FailureInjector:
    """Explicit, test-only failure injector disabled by default."""

    def __init__(self, enabled: bool = False, rules: list[FailureRule] | None = None) -> None:
        self.enabled = enabled
        self.rules: list[FailureRule] = list(rules or [])
        self.history: list[dict[str, str | int]] = []

    def add_rule(self, rule: FailureRule) -> None:
        """Register a failure rule."""
        self.rules.append(rule)

    def maybe_trigger(self, target: str) -> None:
        """Raise InjectedFailureError if enabled and an active rule matches `target`."""
        if not self.enabled:
            return

        for rule in self.rules:
            if rule.target == target and rule._triggered_count < rule.fail_count:
                rule._triggered_count += 1
                default_msg = (
                    f"[TEST-ONLY FAILURE INJECTION] Simulated {rule.failure_type} "
                    f"on '{target}' (attempt {rule._triggered_count}/{rule.fail_count})."
                )
                msg = f"[TEST-ONLY FAILURE INJECTION] {rule.message}" if rule.message else default_msg
                self.history.append(
                    {
                        "target": target,
                        "failure_type": rule.failure_type,
                        "attempt": rule._triggered_count,
                        "message": msg,
                    }
                )
                raise InjectedFailureError(
                    target=target,
                    failure_type=rule.failure_type,
                    message=msg,
                )

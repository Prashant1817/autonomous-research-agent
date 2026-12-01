"""Safe AST-based arithmetic calculator tool (never uses eval/exec)."""

from __future__ import annotations

import ast
import math
import operator
from typing import Callable

from pydantic import BaseModel, Field, field_validator

from tools.base import BaseTool, ToolResult


_BINARY_OPERATORS: dict[type[ast.operator], Callable[[float, float], float]] = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}

_UNARY_OPERATORS: dict[type[ast.unaryop], Callable[[float], float]] = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
}

_SAFE_FUNCTIONS: dict[str, Callable[..., float]] = {
    "abs": abs,
    "round": round,
    "min": min,
    "max": max,
    "sqrt": math.sqrt,
    "pow": pow,
}


class CalculatorInput(BaseModel):
    """Validated input schema for the safe calculator tool."""

    expression: str = Field(
        ...,
        min_length=1,
        max_length=200,
        description="Arithmetic expression, e.g. '(1250 - 980) / 980 * 100' or 'sqrt(144) + 5'.",
    )

    @field_validator("expression")
    @classmethod
    def strip_expression(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Expression cannot be empty.")
        return cleaned


class CalculatorOutput(BaseModel):
    """Validated output schema for calculator."""

    expression: str
    result: float


class CalculatorTool(BaseTool):
    """Evaluate mathematical expressions safely using Python's AST without eval/exec."""

    name = "calculator"
    description = (
        "Safely evaluate numeric arithmetic expressions (supports +, -, *, /, //, %, **, "
        "and abs, round, min, max, sqrt, pow) for quantitative comparisons."
    )
    input_model = CalculatorInput
    output_model = CalculatorOutput

    def _execute(self, validated_input: CalculatorInput) -> ToolResult:
        try:
            tree = ast.parse(validated_input.expression, mode="eval")
            value = self._eval_node(tree.body)
        except ZeroDivisionError:
            return ToolResult(
                tool_name=self.name,
                success=False,
                error_type="validation_error",
                error_message="Division by zero is not allowed.",
                retryable=False,
            )
        except (ValueError, SyntaxError, TypeError, OverflowError) as exc:
            return ToolResult(
                tool_name=self.name,
                success=False,
                error_type="validation_error",
                error_message=f"Invalid mathematical expression: {exc}",
                retryable=False,
            )

        return ToolResult(
            tool_name=self.name,
            success=True,
            data={
                "expression": validated_input.expression,
                "result": float(value),
            },
        )

    def _eval_node(self, node: ast.AST) -> float:
        """Recursively evaluate whitelisted AST nodes only."""
        if isinstance(node, ast.Constant):
            if isinstance(node.value, bool) or not isinstance(node.value, (int, float)):
                raise ValueError("Only numeric constants are permitted.")
            return float(node.value)

        if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY_OPERATORS:
            return _UNARY_OPERATORS[type(node.op)](self._eval_node(node.operand))

        if isinstance(node, ast.BinOp) and type(node.op) in _BINARY_OPERATORS:
            left = self._eval_node(node.left)
            right = self._eval_node(node.right)
            if isinstance(node.op, ast.Pow) and abs(right) > 1000:
                raise ValueError("Exponent magnitude exceeds safe limit (1000).")
            return _BINARY_OPERATORS[type(node.op)](left, right)

        if isinstance(node, ast.Call):
            if not isinstance(node.func, ast.Name) or node.func.id not in _SAFE_FUNCTIONS:
                raise ValueError("Unsupported function call in expression.")
            if node.keywords:
                raise ValueError("Keyword arguments are not permitted.")
            args = [self._eval_node(arg) for arg in node.args]
            return float(_SAFE_FUNCTIONS[node.func.id](*args))

        raise ValueError(f"Disallowed syntax element: {type(node).__name__}")

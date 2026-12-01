"""Tool registry and public exports."""

from tools.base import BaseTool, ToolResult
from tools.calculator import CalculatorTool
from tools.web_search import WebSearchTool
from tools.webpage_reader import WebpageReaderTool

__all__ = [
    "BaseTool",
    "ToolResult",
    "WebSearchTool",
    "WebpageReaderTool",
    "CalculatorTool",
    "build_default_tools",
]


def build_default_tools(timeout_seconds: float = 15.0) -> dict[str, BaseTool]:
    """Instantiate the default tool registry keyed by tool name."""
    tools: list[BaseTool] = [
        WebSearchTool(timeout_seconds=timeout_seconds),
        WebpageReaderTool(timeout_seconds=timeout_seconds),
        CalculatorTool(),
    ]
    return {tool.name: tool for tool in tools}

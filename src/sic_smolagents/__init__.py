"""SIC escrow tools for smolagents, over the sic-escrow-mcp stdio server."""

from .client import McpError, SicMcpClient, StdioMcpTransport
from .mock import MockSicTransport
from .safety import SafetyError, SicConfig
from .tools import ROLE_TOOL_CLASSES, SMOLAGENTS_AVAILABLE, make_tools

__all__ = [
    "McpError",
    "MockSicTransport",
    "ROLE_TOOL_CLASSES",
    "SMOLAGENTS_AVAILABLE",
    "SafetyError",
    "SicConfig",
    "SicMcpClient",
    "StdioMcpTransport",
    "make_tools",
]

__version__ = "0.2.0"

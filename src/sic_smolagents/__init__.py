"""SIC escrow tools for smolagents, over the sic-escrow-mcp stdio server."""

from .client import McpError, SicMcpClient, StdioMcpTransport
from .mock import MockSicTransport
from .safety import SafetyError, SicConfig
from .tools import SMOLAGENTS_AVAILABLE, make_tools

__all__ = [
    "McpError",
    "MockSicTransport",
    "SMOLAGENTS_AVAILABLE",
    "SafetyError",
    "SicConfig",
    "SicMcpClient",
    "StdioMcpTransport",
    "make_tools",
]

__version__ = "0.1.0"

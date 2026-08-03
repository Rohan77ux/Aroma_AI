"""
MCP (Model Context Protocol) client module for Aroma AI.

Provides dynamic MCP server management, connection caching,
tool loading, and FastAPI REST APIs — all isolated from the
existing application architecture.
"""

from mcp_client.manager import mcp_manager
from mcp_client.router import mcp_router

__all__ = ["mcp_manager", "mcp_router"]

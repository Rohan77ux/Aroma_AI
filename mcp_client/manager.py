"""Discover only approved read-only tools, without cross-request connection state."""

import asyncio
import logging
import re
from db import SessionLocal
from mcp_client.models import MCPServer
from mcp_client.schemas import MCPServerTestResponse

logger = logging.getLogger(__name__)


class MCPManager:
    async def _discover(self, name, config):
        from langchain_mcp_adapters.client import MultiServerMCPClient

        client = MultiServerMCPClient({name: config})
        return await asyncio.wait_for(client.get_tools(), timeout=12)

    async def load_tools(self, user_id):
        with SessionLocal() as db:
            servers = db.query(MCPServer).filter_by(user_id=user_id, enabled=True).all()
        tools = {}
        for server in servers:
            try:
                prefix = re.sub(r"[^a-zA-Z0-9_-]+", "_", server.name).strip("_")[:32]
                for tool in await self._discover(server.name, server.to_client_config()):
                    qualified = f"{prefix}_{tool.name}"[:64]
                    if hasattr(tool, "model_copy"):
                        tool = tool.model_copy(update={"name": qualified})
                    tools.setdefault(qualified, tool)
            except Exception:
                logger.warning("Integration unavailable")
        try:
            from mcp_client.gmail import gmail_tools
            for tool in gmail_tools(user_id):
                tools.setdefault(tool.name, tool)
        except Exception:
            logger.warning("Gmail integration unavailable")
        return list(tools.values())

    async def test_server(self, server):
        try:
            tools = await self._discover(server.name, server.to_client_config())
            return MCPServerTestResponse(
                reachable=True,
                server_name=server.name,
                tools=[{"name": tool.name} for tool in tools],
            )
        except Exception:
            return MCPServerTestResponse(
                reachable=False,
                server_name=server.name,
                error="Check the public HTTPS endpoint and its MCP authentication requirements.",
            )


mcp_manager = MCPManager()

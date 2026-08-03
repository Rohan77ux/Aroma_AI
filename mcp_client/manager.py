"""
MCP Manager — the main integration point between Aroma AI and MCP servers.

Handles:
  - Loading tools from all enabled MCP servers for a user
  - Connection lifecycle (connect, cache, reconnect)
  - Graceful degradation (one server failing doesn't crash the app)
  - Cache invalidation on config changes
"""

from __future__ import annotations

import logging
from typing import Optional

from sqlalchemy.orm import Session as DBSession
from langchain_core.tools import BaseTool

from mcp_client.cache import connection_cache

logger = logging.getLogger("mcp.manager")


class MCPManager:
    """
    Manages MCP server connections and tool loading for the Aroma AI agent.

    Usage:
        mcp_tools = await mcp_manager.load_tools("demo_user", db)
        all_tools = internal_tools + mcp_tools
    """

    def __init__(self) -> None:
        self._cache = connection_cache

    async def load_tools(
        self,
        user_id: str,
        db: Optional[DBSession] = None,
    ) -> list[BaseTool]:
        """
        Load tools from all enabled MCP servers for a user.

        1. Query enabled MCPServer records from the database
        2. Build config dict for MultiServerMCPClient
        3. Check cache for existing client, create new one if needed
        4. Call client.get_tools()
        5. Return merged tool list

        If any single server fails, it is skipped and the error is logged.
        Returns an empty list if no servers are configured or all fail.
        """
        if db is None:
            # Lazy import to avoid circular dependency at module load
            from db import SessionLocal
            db = SessionLocal()
            should_close = True
        else:
            should_close = False

        try:
            return await self._load_tools_impl(user_id, db)
        except Exception as e:
            logger.error("Failed to load MCP tools for user %s: %s", user_id, e)
            return []
        finally:
            if should_close:
                db.close()

    async def _load_tools_impl(
        self, user_id: str, db: DBSession
    ) -> list[BaseTool]:
        """Core tool-loading logic."""
        from mcp_client.models import MCPServer

        servers = (
            db.query(MCPServer)
            .filter(MCPServer.user_id == user_id, MCPServer.enabled == True)
            .all()
        )

        if not servers:
            logger.debug("No enabled MCP servers for user %s", user_id)
            return []

        # Build config dict: {server_name: {transport config}}
        config: dict[str, dict] = {}
        for server in servers:
            try:
                config[server.name] = server.to_client_config()
            except Exception as e:
                logger.warning(
                    "Invalid config for MCP server '%s' (id=%s): %s",
                    server.name, server.id, e,
                )

        if not config:
            return []

        # Try to get cached client
        cached_client = await self._cache.get(user_id, config)
        if cached_client is not None:
            logger.debug("Using cached MCP client for user %s", user_id)
            try:
                tools = cached_client.get_tools()
                logger.info(
                    "Loaded %d MCP tools for user %s (cached)",
                    len(tools), user_id,
                )
                return tools
            except Exception as e:
                logger.warning(
                    "Cached MCP client failed for user %s, reconnecting: %s",
                    user_id, e,
                )
                await self._cache.invalidate(user_id)

        # Create new client — connect to each server individually for
        # graceful degradation (one failing server won't block others)
        tools: list[BaseTool] = []
        successful_configs: dict[str, dict] = {}

        for server_name, server_config in config.items():
            try:
                server_tools = await self._load_single_server_tools(
                    server_name, server_config
                )
                tools.extend(server_tools)
                successful_configs[server_name] = server_config
                logger.info(
                    "Connected to MCP server '%s': %d tools loaded",
                    server_name, len(server_tools),
                )
            except Exception as e:
                logger.error(
                    "Failed to connect to MCP server '%s': %s",
                    server_name, e,
                )

        logger.info(
            "Total MCP tools loaded for user %s: %d (from %d/%d servers)",
            user_id, len(tools), len(successful_configs), len(config),
        )

        return tools

    async def _load_single_server_tools(
        self, server_name: str, server_config: dict
    ) -> list[BaseTool]:
        """Load tools from a single MCP server using MultiServerMCPClient."""
        from langchain_mcp_adapters.client import MultiServerMCPClient

        client = MultiServerMCPClient({server_name: server_config})

        return await client.get_tools()

    async def test_server(
        self, server_name: str, server_config: dict
    ) -> tuple[bool, list[dict], Optional[str]]:
        """
        Test connectivity to a single MCP server.

        Returns:
            (reachable, tools_info, error_message)
        """
        try:
            tools = await self._load_single_server_tools(server_name, server_config)
            tools_info = [
                {
                    "name": t.name,
                    "description": getattr(t, "description", None),
                }
                for t in tools
            ]
            logger.info(
                "MCP server '%s' test successful: %d tools", server_name, len(tools)
            )
            return True, tools_info, None
        except Exception as e:
            logger.error("MCP server '%s' test failed: %s", server_name, e)
            return False, [], str(e)

    async def invalidate_cache(self, user_id: str) -> None:
        """Invalidate cached connections for a user (call after config changes)."""
        await self._cache.invalidate(user_id)
        logger.info("Cache invalidated for user %s", user_id)

    async def shutdown(self) -> None:
        """Clean up all cached connections on application shutdown."""
        await self._cache.invalidate_all()
        logger.info("MCP manager shut down — all connections closed")


# Module-level singleton
mcp_manager = MCPManager()

"""
FastAPI router for MCP server management.

Provides REST endpoints for registering, listing, updating, deleting,
enabling/disabling, and testing MCP servers. All endpoints are scoped
to a user_id (currently following the existing "demo_user" pattern).
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from db import SessionLocal
from mcp_client import crud
from mcp_client.manager import mcp_manager
from mcp_client.schemas import (
    MCPServerCreate,
    MCPServerResponse,
    MCPServerTestResponse,
    MCPServerUpdate,
    MCPToolInfo,
)

logger = logging.getLogger("mcp.router")

mcp_router = APIRouter(prefix="/mcp", tags=["MCP Servers"])


# ===========================
# DB Dependency (same pattern as main.py)
# ===========================
def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


# ===========================
# CRUD Endpoints
# ===========================

@mcp_router.post(
    "/servers",
    response_model=MCPServerResponse,
    status_code=201,
    summary="Register a new MCP server",
)
async def create_server(
    data: MCPServerCreate,
    user_id: str = Query(default="demo_user"),
    db: Session = Depends(get_db),
):
    """Register a new MCP server configuration for the user."""
    server = crud.create_server(db, user_id, data)
    # Invalidate cache so new server is picked up on next tool load
    await mcp_manager.invalidate_cache(user_id)
    logger.info("Created MCP server '%s' (id=%s) for user %s", server.name, server.id, user_id)
    return server


@mcp_router.get(
    "/servers",
    response_model=list[MCPServerResponse],
    summary="List all MCP servers",
)
def list_servers(
    user_id: str = Query(default="demo_user"),
    db: Session = Depends(get_db),
):
    """List all MCP servers registered by the user."""
    return crud.get_servers(db, user_id)


@mcp_router.get(
    "/servers/{server_id}",
    response_model=MCPServerResponse,
    summary="Get MCP server details",
)
def get_server(
    server_id: str,
    user_id: str = Query(default="demo_user"),
    db: Session = Depends(get_db),
):
    """Get details of a specific MCP server."""
    return crud.get_server(db, server_id, user_id)


@mcp_router.put(
    "/servers/{server_id}",
    response_model=MCPServerResponse,
    summary="Update MCP server config",
)
async def update_server(
    server_id: str,
    data: MCPServerUpdate,
    user_id: str = Query(default="demo_user"),
    db: Session = Depends(get_db),
):
    """Update an existing MCP server configuration."""
    server = crud.update_server(db, server_id, user_id, data)
    await mcp_manager.invalidate_cache(user_id)
    logger.info("Updated MCP server '%s' (id=%s)", server.name, server.id)
    return server


@mcp_router.delete(
    "/servers/{server_id}",
    status_code=204,
    summary="Delete MCP server",
)
async def delete_server(
    server_id: str,
    user_id: str = Query(default="demo_user"),
    db: Session = Depends(get_db),
):
    """Permanently delete an MCP server configuration."""
    crud.delete_server(db, server_id, user_id)
    await mcp_manager.invalidate_cache(user_id)
    logger.info("Deleted MCP server %s for user %s", server_id, user_id)


@mcp_router.post(
    "/servers/{server_id}/enable",
    response_model=MCPServerResponse,
    summary="Enable MCP server",
)
async def enable_server(
    server_id: str,
    user_id: str = Query(default="demo_user"),
    db: Session = Depends(get_db),
):
    """Enable a previously disabled MCP server."""
    server = crud.set_server_enabled(db, server_id, user_id, enabled=True)
    await mcp_manager.invalidate_cache(user_id)
    logger.info("Enabled MCP server '%s' (id=%s)", server.name, server.id)
    return server


@mcp_router.post(
    "/servers/{server_id}/disable",
    response_model=MCPServerResponse,
    summary="Disable MCP server",
)
async def disable_server(
    server_id: str,
    user_id: str = Query(default="demo_user"),
    db: Session = Depends(get_db),
):
    """Disable an MCP server without deleting it. Disabled servers won't contribute tools."""
    server = crud.set_server_enabled(db, server_id, user_id, enabled=False)
    await mcp_manager.invalidate_cache(user_id)
    logger.info("Disabled MCP server '%s' (id=%s)", server.name, server.id)
    return server


@mcp_router.post(
    "/servers/{server_id}/test",
    response_model=MCPServerTestResponse,
    summary="Test MCP server connectivity",
)
async def test_server(
    server_id: str,
    user_id: str = Query(default="demo_user"),
    db: Session = Depends(get_db),
):
    """
    Test connectivity to an MCP server and list available tools.
    Does NOT require the server to be enabled.
    """
    server = crud.get_server(db, server_id, user_id)

    try:
        config = server.to_client_config()
    except ValueError as e:
        return MCPServerTestResponse(
            reachable=False,
            server_name=server.name,
            error=str(e),
        )

    reachable, tools_info, error = await mcp_manager.test_server(
        server.name, config
    )

    return MCPServerTestResponse(
        reachable=reachable,
        server_name=server.name,
        tools=[MCPToolInfo(**t) for t in tools_info],
        error=error,
    )

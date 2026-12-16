"""
CRUD operations for MCP server configurations.

All functions take a SQLAlchemy Session and operate on the mcp_servers table.
Duplicate name validation is enforced per user.
"""

from __future__ import annotations

from typing import Optional

from sqlalchemy.orm import Session
from fastapi import HTTPException, status

from mcp_client.models import MCPServer
from mcp_client.schemas import MCPServerCreate, MCPServerUpdate


def _check_duplicate_name(
    db: Session,
    user_id: str,
    name: str,
    exclude_id: Optional[str] = None,
) -> None:
    """Raise 409 if another server with the same name exists for this user."""
    query = db.query(MCPServer).filter(
        MCPServer.user_id == user_id,
        MCPServer.name == name,
    )
    if exclude_id:
        query = query.filter(MCPServer.id != exclude_id)

    if query.first():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"An MCP server named '{name}' already exists for this user.",
        )


def create_server(db: Session, user_id: str, data: MCPServerCreate) -> MCPServer:
    """Register a new MCP server for a user."""
    _check_duplicate_name(db, user_id, data.name)

    from mcp_client.policy import seal_token
    server = MCPServer(
        user_id=user_id,
        name=data.name,
        transport=data.transport,
        url=data.url,
        enabled=data.enabled,
        headers={"authorization_token": seal_token(data.auth_token)} if data.auth_token else None,
    )
    db.add(server)
    db.commit()
    db.refresh(server)
    return server


def get_server(db: Session, server_id: str, user_id: str) -> MCPServer:
    """Fetch a single MCP server by ID, scoped to user."""
    server = (
        db.query(MCPServer)
        .filter(
            MCPServer.id == server_id,
            MCPServer.user_id == user_id,
        )
        .first()
    )

    if not server:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"MCP server '{server_id}' not found.",
        )
    return server


def get_servers(db: Session, user_id: str) -> list[MCPServer]:
    """List all MCP servers for a user."""
    return (
        db.query(MCPServer)
        .filter(MCPServer.user_id == user_id)
        .order_by(MCPServer.created_at.desc())
        .all()
    )


def update_server(
    db: Session, server_id: str, user_id: str, data: MCPServerUpdate
) -> MCPServer:
    """Update an existing MCP server config (partial update)."""
    server = get_server(db, server_id, user_id)

    update_data = data.model_dump(exclude_unset=True)
    auth_token = update_data.pop("auth_token", None)
    if auth_token is not None:
        from mcp_client.policy import seal_token
        server.headers = {"authorization_token": seal_token(auth_token)}

    # Validate name uniqueness if name is being changed
    if "name" in update_data and update_data["name"] != server.name:
        _check_duplicate_name(db, user_id, update_data["name"], exclude_id=server_id)

    if update_data.get("enabled", server.enabled):
        from mcp_client.policy import endpoint

        try:
            endpoint(update_data.get("url", server.url))
            if update_data.get("transport", server.transport) != "http":
                raise ValueError("Unsupported transport")
        except ValueError as exc:
            raise HTTPException(422, str(exc))

    for key, value in update_data.items():
        setattr(server, key, value)

    db.commit()
    db.refresh(server)
    return server


def delete_server(db: Session, server_id: str, user_id: str) -> None:
    """Permanently delete an MCP server."""
    server = get_server(db, server_id, user_id)
    db.delete(server)
    db.commit()


def set_server_enabled(
    db: Session, server_id: str, user_id: str, enabled: bool
) -> MCPServer:
    """Enable or disable an MCP server."""
    return update_server(db, server_id, user_id, MCPServerUpdate(enabled=enabled))

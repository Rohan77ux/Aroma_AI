"""
SQLAlchemy model for persisting MCP server configurations.

Each user can register multiple MCP servers (approved streamable HTTPS transport).
Servers can be individually enabled/disabled without deletion.
"""

import uuid
from sqlalchemy import Column, String, Boolean, Text, TIMESTAMP, JSON, UniqueConstraint
from sqlalchemy.sql import func

from db import Base


class MCPServer(Base):
    __tablename__ = "mcp_servers"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id = Column(String, nullable=False, index=True)
    name = Column(String, nullable=False)

    # Transport: "http" or "stdio"
    transport = Column(String, nullable=False)

    # HTTP transport fields
    url = Column(Text, nullable=True)
    headers = Column(JSON, nullable=True)

    # Legacy data retained for migration only. Never executed.
    command = Column(String, nullable=True)
    args = Column(JSON, nullable=True)
    env = Column(JSON, nullable=True)

    enabled = Column(Boolean, default=True, nullable=False)

    created_at = Column(TIMESTAMP, server_default=func.now())
    updated_at = Column(
        TIMESTAMP,
        server_default=func.now(),
        onupdate=func.now(),
    )

    def __repr__(self) -> str:
        return (
            f"<MCPServer(id={self.id!r}, name={self.name!r}, "
            f"transport={self.transport!r}, enabled={self.enabled})>"
        )

    def to_client_config(self):
        from mcp_client.policy import client_factory, endpoint

        if self.transport != "http":
            raise ValueError("Unsupported legacy integration")
        url = endpoint(self.url)
        config = {
            "transport": "streamable_http",
            "url": url,
            "httpx_client_factory": client_factory(url),
        }
        if self.headers and self.headers.get("authorization_token"):
            from mcp_client.policy import open_token
            config["headers"] = {"Authorization": "Bearer " + open_token(self.headers["authorization_token"])}
        return config


class OAuthCredential(Base):
    __tablename__ = "oauth_credentials"
    __table_args__ = (UniqueConstraint("user_id", "provider", name="uq_oauth_user_provider"),)

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id = Column(String, nullable=False, index=True)
    provider = Column(String, nullable=False)
    email = Column(String, nullable=False)
    encrypted_refresh_token = Column(Text, nullable=False)

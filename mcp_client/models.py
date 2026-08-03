"""
SQLAlchemy model for persisting MCP server configurations.

Each user can register multiple MCP servers (HTTP or STDIO transport).
Servers can be individually enabled/disabled without deletion.
"""

import uuid
from sqlalchemy import Column, String, Boolean, Text, TIMESTAMP, JSON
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

    # STDIO transport fields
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

    def to_client_config(self) -> dict:
        """Convert this record into the dict format expected by MultiServerMCPClient."""
        if self.transport in ("http", "sse"):
            config = {
                "transport": self.transport,
                "url": self.url,
            }
            if self.headers:
                config["headers"] = self.headers
        elif self.transport == "stdio":
            config = {
                "transport": "stdio",
                "command": self.command,
                "args": self.args or [],
            }
            if self.env:
                config["env"] = self.env
        else:
            raise ValueError(f"Unknown transport: {self.transport!r}")
        return config

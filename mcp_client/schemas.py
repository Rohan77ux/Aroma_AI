"""
Pydantic schemas for MCP server API request/response validation.

Enforces transport-specific field requirements:
  - HTTP requires `url`, rejects `command`/`args`
  - STDIO requires `command`, rejects `url`
"""

from __future__ import annotations

from datetime import datetime
from typing import Optional

from pydantic import BaseModel, Field, model_validator


# ===========================
# Input Schemas
# ===========================

class MCPServerCreate(BaseModel):
    """Validated input for registering a new MCP server."""

    name: str = Field(..., min_length=1, max_length=100, description="Unique server name per user")
    transport: str = Field(..., description="Transport type: 'http', 'sse' or 'stdio'")

    # HTTP/SSE fields
    url: Optional[str] = Field(None, description="Server URL (required for HTTP/SSE transport)")
    headers: Optional[dict] = Field(None, description="Optional HTTP headers")

    # STDIO fields
    command: Optional[str] = Field(None, description="Command to run (required for STDIO transport)")
    args: Optional[list[str]] = Field(None, description="Command arguments")
    env: Optional[dict[str, str]] = Field(None, description="Environment variables for STDIO process")

    @model_validator(mode="after")
    def validate_transport_fields(self) -> "MCPServerCreate":
        transport = self.transport.lower().strip()

        if transport not in ("http", "sse", "stdio"):
            raise ValueError(f"Invalid transport '{self.transport}'. Must be 'http', 'sse' or 'stdio'.")

        self.transport = transport

        if transport in ("http", "sse"):
            if not self.url:
                raise ValueError(f"Field 'url' is required for {transport.upper()} transport.")
            if not self.url.startswith(("http://", "https://")):
                raise ValueError(f"Invalid URL '{self.url}'. Must start with http:// or https://.")
            if self.command or self.args:
                raise ValueError(f"Fields 'command' and 'args' are not allowed for {transport.upper()} transport.")
        elif transport == "stdio":
            if not self.command:
                raise ValueError("Field 'command' is required for STDIO transport.")
            if self.url:
                raise ValueError("Field 'url' is not allowed for STDIO transport.")

        return self


class MCPServerUpdate(BaseModel):
    """Partial update schema — only provided fields are updated."""

    name: Optional[str] = Field(None, min_length=1, max_length=100)
    transport: Optional[str] = None
    url: Optional[str] = None
    headers: Optional[dict] = None
    command: Optional[str] = None
    args: Optional[list[str]] = None
    env: Optional[dict[str, str]] = None
    enabled: Optional[bool] = None

    @model_validator(mode="after")
    def validate_transport_fields(self) -> "MCPServerUpdate":
        # Only validate if transport is being changed
        if self.transport is not None:
            transport = self.transport.lower().strip()
            if transport not in ("http", "sse", "stdio"):
                raise ValueError(f"Invalid transport '{self.transport}'. Must be 'http', 'sse' or 'stdio'.")
            self.transport = transport

        # URL format validation if provided
        if self.url is not None and not self.url.startswith(("http://", "https://")):
            raise ValueError(f"Invalid URL '{self.url}'. Must start with http:// or https://.")

        return self


# ===========================
# Output Schemas
# ===========================

class MCPServerResponse(BaseModel):
    """Full server details returned from API."""

    id: str
    user_id: str
    name: str
    transport: str
    url: Optional[str] = None
    headers: Optional[dict] = None
    command: Optional[str] = None
    args: Optional[list[str]] = None
    env: Optional[dict[str, str]] = None
    enabled: bool
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None

    model_config = {"from_attributes": True}


class MCPToolInfo(BaseModel):
    """Info about a single tool discovered from an MCP server."""

    name: str
    description: Optional[str] = None


class MCPServerTestResponse(BaseModel):
    """Result of testing connectivity to an MCP server."""

    reachable: bool
    server_name: str
    tools: list[MCPToolInfo] = []
    error: Optional[str] = None

from datetime import datetime
from pydantic import BaseModel, ConfigDict, Field, field_validator
from typing import Literal
from mcp_client.policy import endpoint


class MCPServerUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str | None = Field(None, min_length=1, max_length=100)
    transport: Literal["http"] | None = None
    url: str | None = None
    enabled: bool | None = None
    auth_token: str | None = Field(None, min_length=1, max_length=4096)

    @field_validator("url")
    @classmethod
    def validate_url(cls, value):
        return endpoint(value)

    @field_validator("name", "transport", "enabled")
    @classmethod
    def required_when_present(cls, value):
        if value is None:
            raise ValueError("Field cannot be null")
        return value


class MCPServerCreate(MCPServerUpdate):
    name: str = Field(min_length=1, max_length=100)
    transport: Literal["http"] = "http"
    url: str
    enabled: bool = False


class MCPServerResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    name: str
    transport: str
    enabled: bool
    created_at: datetime | None = None


class MCPToolInfo(BaseModel):
    name: str
    description: str | None = None


class MCPServerTestResponse(BaseModel):
    reachable: bool
    server_name: str
    tools: list[MCPToolInfo] = Field(default_factory=list)
    error: str | None = None

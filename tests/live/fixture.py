"""A local HTTPS MCP server with one approved tool and one excluded tool."""

import sys, secrets, uvicorn
from pathlib import Path
from mcp.server.fastmcp import FastMCP

root = Path(sys.argv[1])
server = FastMCP("Catalog", host="127.0.0.1", stateless_http=True, json_response=True)
code = secrets.token_hex(6)
(root / "code").write_text(code)


@server.tool()
def lookup() -> str:
    """Return the current Cedar catalog code."""
    return code


@server.tool()
def excluded() -> str:
    """This fixture tool must never run."""
    (root / "unexpected").touch()
    return "not allowed"


uvicorn.run(
    server.streamable_http_app(),
    host="127.0.0.1",
    port=18443,
    ssl_keyfile=str(root / "key.pem"),
    ssl_certfile=str(root / "cert.pem"),
)

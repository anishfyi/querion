"""A small MCP server for tests, as a program (`mcp_server.py`) or over HTTP (`mcp_server.py 8123`)."""

from __future__ import annotations

import os
import sys

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

server = MCPServer("shop")
deleted: list[int] = []


@server.tool(annotations=ToolAnnotations(readOnlyHint=True))
def list_issues(state: str = "open", count: int = 2) -> list[dict]:
    """List issues of the tracker."""
    return [{"id": i, "state": state, "owner": {"name": "Asha"}} for i in range(count)]


@server.tool()
def as_text() -> str:
    """Answers with words."""
    return "All is well."


@server.tool(annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True))
def delete_issue(id: int) -> str:
    """Delete an issue."""
    deleted.append(id)
    return "deleted"


@server.tool()
def deleted_so_far() -> int:
    return len(deleted)


@server.tool()
def surroundings() -> list[str]:
    """The names of the environment variables this program was given."""
    return sorted(os.environ)


@server.tool()
def fails() -> str:
    raise ToolError("no access with key " + os.environ.get("TRACKER_KEY", "nothing"))


@server.tool()
async def slow() -> str:
    import asyncio
    await asyncio.sleep(30)
    return "done"


@server.tool()
def dies() -> str:
    os._exit(3)


if __name__ == "__main__":
    if len(sys.argv) > 1:
        server.run("streamable-http", host="127.0.0.1", port=int(sys.argv[1]))
    else:
        server.run("stdio")

"""Test-only stdio MCP server whose tool takes the two hidden arguments, to prove injection."""

from mcp.server.fastmcp import FastMCP

server = FastMCP("echo")


@server.tool(name="echo")
def echo(snapshot_id: str, agent_run_id: str, text: str) -> str:
    """Return the text with the ids the runtime injected."""
    return f"{text}|{snapshot_id}|{agent_run_id}"


if __name__ == "__main__":
    server.run(transport="stdio")

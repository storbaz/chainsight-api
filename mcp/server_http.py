"""ChainSight MCP Server — HTTP transport for public access."""

from chainsight_mcp import mcp

if __name__ == "__main__":
    mcp.run(transport="streamable-http", host="0.0.0.0", port=8001)

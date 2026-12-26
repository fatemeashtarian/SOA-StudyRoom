from mcp.server.fastmcp import FastMCP

server = FastMCP("Group calendar")
busy = {"Ali": [12, 14], "Sara": [11, 12], "Mina": [14]}

@server.tool()
def availability(members: list[str]) -> dict:
    """Find common free one-hour slots on the demo day."""
    if not members or not set(members) <= busy.keys():
        raise ValueError("Invalid group")
    return {"hours": [h for h in range(9, 17)
                      if all(h not in busy[name] for name in members)]}

if __name__ == "__main__":
    server.run()

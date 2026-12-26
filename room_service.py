from mcp.server.fastmcp import FastMCP

server = FastMCP("Room booking")
rooms = {"A": (2, [10, 13]), "B": (4, [11, 13, 15]), "C": (6, [9, 16])}
booked = set()

@server.tool()
def offers(hour: int, size: int) -> dict:
    """List rooms for the requested group and hour."""
    return {"rooms": [{"id": name, "capacity": cap}
                      for name, (cap, hours) in rooms.items()
                      if 0 < size <= cap and hour in hours and (name, hour) not in booked]}

@server.tool()
def reserve(room: str, hour: int, size: int) -> dict:
    """Recheck availability and book for this server session."""
    if room not in [r["id"] for r in offers(hour, size)["rooms"]]:
        return {"ok": False}
    booked.add((room, hour))
    return {"ok": True, "room": room, "hour": hour}

if __name__ == "__main__":
    server.run()

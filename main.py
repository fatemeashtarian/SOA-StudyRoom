"""Study-room agents. Mediation lives in mediation.py; this module wires MCP."""
import asyncio
import json
import os
import sys
import urllib.request
from contextlib import AsyncExitStack, asynccontextmanager
from pathlib import Path
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from mediation import Bus


@asynccontextmanager
async def connect():
    """Start both MCP servers on stdio and hand their sessions to the bus."""
    async with AsyncExitStack() as stack:
        sessions = {}
        for name in ("calendar", "room"):
            path = Path(__file__).with_name(name + "_service.py")
            params = StdioServerParameters(command=sys.executable, args=[str(path)])
            streams = await stack.enter_async_context(stdio_client(params))
            session = await stack.enter_async_context(ClientSession(*streams))
            await session.initialize()
            sessions[name] = session
        yield Bus(sessions)


def choose(role, options, score):
    """Use a local utility policy or a constrained chat-completions model."""
    if not os.getenv("SOA_MODEL"):
        return min(options, key=score)
    payload = {"model": os.environ["SOA_MODEL"], "messages": [
        {"role": "system", "content": role + " Return just the zero-based index as an integer."},
        {"role": "user", "content": json.dumps(options)}]}
    url = os.getenv("SOA_URL", "https://openrouter.ai/api/v1/chat/completions")
    req = urllib.request.Request(url, json.dumps(payload).encode(),
        {"Content-Type": "application/json", "Authorization": "Bearer " + os.environ["SOA_KEY"]})
    with urllib.request.urlopen(req, timeout=40) as response:
        index = int(json.load(response)["choices"][0]["message"]["content"].strip())
    if not 0 <= index < len(options):
        raise ValueError("Invalid model selection")
    return options[index]


class RoomAgent:
    def __init__(self, bus):
        self.bus = bus

    async def reply(self, hour, members):
        args = dict(hour=hour, members=members)
        options = (await self.bus.request("find", **args))["rooms"]
        if not options:
            return {"ok": False, "reason": "no suitable room"}
        room = choose("Room agent: minimize unused seats.", options,
                      lambda r: r["capacity"])
        return await self.bus.request("book", room=room["id"], **args)


class CalendarAgent:
    def __init__(self, bus):
        self.bus = bus

    async def negotiate(self, peer, members, target=10):
        hours = (await self.bus.request("free", members=members))["hours"]
        while hours:
            hour = choose(f"Calendar agent: nearest to {target}, prefer earlier ties.",
                          hours, lambda h: (abs(h-target), h))
            hours.remove(hour)
            print("Calendar -> Room: propose", hour)
            answer = await peer.reply(hour, members)
            print("Room -> Calendar:", answer)
            if answer["ok"]:
                return answer
        return {"ok": False, "reason": "exhausted"}


async def main():
    async with connect() as bus:
        return await CalendarAgent(bus).negotiate(RoomAgent(bus), ["Ali", "Sara", "Mina"])


if __name__ == "__main__":
    print(json.dumps(asyncio.run(main())))

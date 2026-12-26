import os
import unittest
from unittest.mock import patch
from main import CalendarAgent, RoomAgent, connect


class Demo(unittest.IsolatedAsyncioTestCase):
    @patch.dict(os.environ, SOA_MODEL="")
    async def test_flow(self):
        async with connect() as bus:
            people = ["Ali", "Sara", "Mina"]
            agent, peer = CalendarAgent(bus), RoomAgent(bus)
            self.assertEqual(await agent.negotiate(peer, people),
                             {"ok": True, "room": "C", "hour": 9})
            self.assertFalse((await bus.request("book", members=people, room="C", hour=9))["ok"])
            self.assertFalse((await peer.reply(10, people))["ok"])
            for h in (13, 15, 16):
                self.assertTrue((await peer.reply(h, people))["ok"])
            self.assertEqual((await agent.negotiate(peer, people))["reason"], "exhausted")
            with self.assertRaisesRegex(RuntimeError, "Fault sequence"):
                await bus.request("missing")
            with self.assertRaisesRegex(RuntimeError, "Invalid group"):
                await bus.request("free", members=["Unknown"])


if __name__ == "__main__":
    unittest.main()

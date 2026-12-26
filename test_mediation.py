"""Independent tests for mediation, reservations, and the optional model path."""
import asyncio
import io
import json
import os
import unittest
from contextlib import redirect_stderr
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from main import CalendarAgent, RoomAgent, choose, connect
from mediation import (
    ContentBasedRouter,
    Mediator,
    MessageContext,
    ROUTES,
    Sequence,
    TransformMediator,
    Bus,
)


def _payload(body):
    return SimpleNamespace(isError=False, structuredContent=body, content=[])


class FakeSession:
    """MCP stand-in. Records calls and returns a structured payload."""

    def __init__(self, body=None, text=None, delay=0):
        self.body = {} if body is None else body
        self.text = text
        self.delay = delay
        self.calls = []

    async def call_tool(self, tool, arguments):
        self.calls.append((tool, dict(arguments)))
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.text is not None:
            return SimpleNamespace(
                isError=False, structuredContent=None,
                content=[SimpleNamespace(text=self.text)])
        return _payload(self.body)


class RoutingTests(unittest.IsolatedAsyncioTestCase):
    async def test_routes_each_action(self):
        router = ContentBasedRouter(ROUTES)
        expected = {
            "free": ("calendar", "availability"),
            "find": ("room", "offers"),
            "book": ("room", "reserve"),
        }
        for action, (endpoint, tool) in expected.items():
            ctx = MessageContext(action, {})
            await router.mediate(ctx)
            self.assertEqual((ctx.properties["endpoint"], ctx.properties["tool"]),
                             (endpoint, tool))


class TransformTests(unittest.IsolatedAsyncioTestCase):
    async def test_members_become_distinct_size(self):
        ctx = MessageContext("book", {"members": ["Ali", "Sara", "Mina"], "hour": 9, "room": "C"})
        await TransformMediator().mediate(ctx)
        self.assertEqual(ctx.body, {"hour": 9, "room": "C", "size": 3})

    async def test_duplicate_members_count_once(self):
        ctx = MessageContext("find", {"members": ["Ali", "Ali"], "hour": 10})
        await TransformMediator().mediate(ctx)
        self.assertEqual(ctx.body, {"hour": 10, "size": 1})


class LoggingTests(unittest.IsolatedAsyncioTestCase):
    async def test_steps_go_to_stderr_without_sensitive_fields(self):
        room = FakeSession({"rooms": []})
        bus = Bus({"calendar": FakeSession(), "room": room})
        stderr = io.StringIO()
        with redirect_stderr(stderr):
            await bus.request(
                "find", members=["Ali", "Sara"], hour=9, token="secret-token")
        text = stderr.getvalue()
        self.assertEqual(text, "".join(line + "\n" for line in bus.logs))
        self.assertIn("[in]", text)
        self.assertIn("[route]", text)
        self.assertIn("[transform]", text)
        self.assertIn("endpoint=room", text)
        self.assertIn("tool=offers", text)
        self.assertIn("size=2", text)
        self.assertNotIn("Ali", text)
        self.assertNotIn("secret-token", text)
        self.assertEqual(room.calls, [("offers", {"hour": 9, "size": 2, "token": "secret-token"})])


class FaultTests(unittest.IsolatedAsyncioTestCase):
    async def test_unknown_action_runs_fault_sequence_once(self):
        bus = Bus({"calendar": FakeSession(), "room": FakeSession()})
        with self.assertRaisesRegex(RuntimeError, "Fault sequence") as caught:
            await bus.request("missing")
        self.assertEqual(str(caught.exception).count("Fault sequence"), 1)
        self.assertIsInstance(caught.exception.__cause__, KeyError)
        self.assertTrue(any(line.startswith("[fault]") and "code=KeyError" in line
                            for line in bus.logs))

    async def test_invalid_group_on_real_calendar(self):
        async with connect() as bus:
            with self.assertRaisesRegex(RuntimeError, "Invalid group"):
                await bus.request("free", members=["Unknown"])
            self.assertTrue(any("code=ValueError" in line for line in bus.logs))

    async def test_fault_sequence_does_not_reenter(self):
        class Boom(Mediator):
            async def mediate(self, ctx):
                raise RuntimeError("boom")

        class FaultBoom(Mediator):
            async def mediate(self, ctx):
                raise RuntimeError("fault-boom")

        fault = Sequence("fault", [FaultBoom()])
        fault.fault = fault
        sequence = Sequence("in", [Boom()], fault=fault)
        with self.assertRaisesRegex(RuntimeError, "^fault-boom$"):
            await sequence.mediate(MessageContext("free", {}))


class ReservationTests(unittest.IsolatedAsyncioTestCase):
    async def test_successful_reservation(self):
        async with connect() as bus:
            body = await bus.request(
                "book", members=["Ali", "Sara", "Mina"], room="C", hour=9)
        self.assertEqual(body, {"ok": True, "room": "C", "hour": 9})
        self.assertFalse(any("Ali" in line for line in bus.logs))

    async def test_failed_reservation(self):
        async with connect() as bus:
            offers = await bus.request(
                "find", members=["Ali", "Sara", "Mina"], hour=10)
            denied = await bus.request(
                "book", members=["Ali", "Sara", "Mina"], room="A", hour=9)
        self.assertEqual(offers["rooms"], [])
        self.assertEqual(denied, {"ok": False})

    async def test_duplicate_booking(self):
        async with connect() as bus:
            first = await bus.request(
                "book", members=["Ali", "Sara", "Mina"], room="C", hour=9)
            second = await bus.request(
                "book", members=["Ali", "Sara", "Mina"], room="C", hour=9)
        self.assertEqual(first, {"ok": True, "room": "C", "hour": 9})
        self.assertEqual(second, {"ok": False})


class NegotiationTests(unittest.IsolatedAsyncioTestCase):
    @patch.dict(os.environ, {"SOA_MODEL": ""})
    async def test_local_agents_book_room_c_at_nine(self):
        async with connect() as bus:
            result = await CalendarAgent(bus).negotiate(
                RoomAgent(bus), ["Ali", "Sara", "Mina"])
        self.assertEqual(result, {"ok": True, "room": "C", "hour": 9})


class EndpointFailureTests(unittest.IsolatedAsyncioTestCase):
    async def test_timeout_uses_fault_sequence(self):
        bus = Bus({"calendar": FakeSession(delay=1), "room": FakeSession()}, timeout=0.05)
        with self.assertRaisesRegex(RuntimeError, "Fault sequence") as caught:
            await bus.request("free", members=["Ali"])
        self.assertIsInstance(caught.exception.__cause__, TimeoutError)
        self.assertTrue(any("code=TimeoutError" in line for line in bus.logs))
        self.assertFalse(any("Ali" in line for line in bus.logs))

    async def test_malformed_response_uses_fault_sequence(self):
        bus = Bus({"calendar": FakeSession(), "room": FakeSession(text="not-json")})
        with self.assertRaisesRegex(RuntimeError, "Fault sequence") as caught:
            await bus.request("find", members=["Ali"], hour=9)
        self.assertIsInstance(caught.exception.__cause__, json.JSONDecodeError)
        self.assertTrue(any("code=JSONDecodeError" in line for line in bus.logs))


class OptionalLLMTests(unittest.TestCase):
    def test_mocked_model_selects_index_without_a_network_call(self):
        options = [{"id": "A", "capacity": 2}, {"id": "C", "capacity": 6}]
        response = MagicMock()
        response.read.return_value = json.dumps(
            {"choices": [{"message": {"content": " 1 "}}]}).encode()
        urlopen = MagicMock()
        urlopen.return_value.__enter__.return_value = response
        env = {
            "SOA_MODEL": "demo-model",
            "SOA_KEY": "sk-test-not-a-real-key",
            "SOA_URL": "https://example.invalid/v1/chat/completions",
        }
        stderr = io.StringIO()
        with patch.dict(os.environ, env), patch("main.urllib.request.urlopen", urlopen), \
                redirect_stderr(stderr):
            chosen = choose("Room agent: minimize unused seats.", options,
                            lambda room: room["capacity"])
        self.assertEqual(chosen, options[1])
        urlopen.assert_called_once()
        request = urlopen.call_args.args[0]
        self.assertEqual(request.full_url, env["SOA_URL"])
        sent = json.loads(request.data.decode())
        self.assertEqual(sent["model"], "demo-model")
        self.assertNotIn(env["SOA_KEY"], json.dumps(sent))
        self.assertNotIn(env["SOA_KEY"], stderr.getvalue())

        urlopen.reset_mock()
        with patch.dict(os.environ, {"SOA_MODEL": ""}), \
                patch("main.urllib.request.urlopen", urlopen):
            local = choose("Room agent: minimize unused seats.", options,
                           lambda room: room["capacity"])
        self.assertEqual(local, options[0])
        urlopen.assert_not_called()


if __name__ == "__main__":
    unittest.main()

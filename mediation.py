"""Small Apache Synapse-style mediation engine.

Synapse mapping:
- MessageContext: the message context (payload plus properties)
- Mediator: one processing step
- Sequence: an ordered chain, with a separate fault sequence
- Endpoint: a named service address (an MCP session)
- ContentBasedRouter: a switch mediator on the action
- TransformMediator: payload transformation
- LogMediator: the log mediator
- SendMediator: the call mediator
- Fault sequence: runs after a failure and does not re-enter
"""
import asyncio
import json
import sys
from dataclasses import dataclass, field


# Action -> (endpoint name, MCP tool). This is the switch source.
ROUTES = {
    "free": ("calendar", "availability"),
    "find": ("room", "offers"),
    "book": ("room", "reserve"),
}

# Same limit the original bus used for an endpoint call.
DEFAULT_TIMEOUT = 10


@dataclass
class MessageContext:
    """In-flight message. Mediators read and update this object only."""

    action: str
    body: dict
    properties: dict = field(default_factory=dict)
    fault: Exception | None = None
    in_fault: bool = False


@dataclass
class Endpoint:
    """Named Synapse endpoint. ``session`` is the live MCP client."""

    name: str
    session: object


class Mediator:
    """Base mediator. Subclasses implement one mediation step."""

    async def mediate(self, ctx: MessageContext) -> None:
        raise NotImplementedError


class Sequence:
    """Run mediators in order. On error, run the fault sequence once.

    If this sequence is already the fault sequence (``fault is None``),
    or a fault sequence is already running (``ctx.in_fault``), the error
    propagates. That prevents the fault sequence from triggering itself.
    """

    def __init__(self, name, mediators, fault=None):
        self.name = name
        self.mediators = list(mediators)
        self.fault = fault

    async def mediate(self, ctx: MessageContext) -> None:
        try:
            for mediator in self.mediators:
                await mediator.mediate(ctx)
        except Exception as exc:
            if ctx.in_fault or self.fault is None:
                raise
            ctx.in_fault = True
            ctx.fault = exc
            ctx.properties["ERROR_CODE"] = type(exc).__name__
            ctx.properties["ERROR_MESSAGE"] = str(exc)
            await self.fault.mediate(ctx)


class ContentBasedRouter(Mediator):
    """Switch mediator: choose the endpoint and tool from the action."""

    def __init__(self, routes):
        self.routes = routes

    async def mediate(self, ctx: MessageContext) -> None:
        endpoint, tool = self.routes[ctx.action]
        ctx.properties.update(endpoint=endpoint, tool=tool)


class TransformMediator(Mediator):
    """Payload transform for room calls: distinct members become ``size``."""

    async def mediate(self, ctx: MessageContext) -> None:
        if ctx.action in ("find", "book"):
            ctx.body["size"] = len(set(ctx.body.pop("members")))


class LogMediator(Mediator):
    """Log mediator. Writes a short diagnostic line to stderr.

    The line keeps the mediation label, action, route, numeric size, and
    error code. Payloads, names, and credentials are left out.
    """

    def __init__(self, bus, label):
        self.bus = bus
        self.label = label

    async def mediate(self, ctx: MessageContext) -> None:
        line = f"[{self.label}] {_diagnostic(ctx)}"
        self.bus.logs.append(line)
        print(line, file=sys.stderr)


class SendMediator(Mediator):
    """Call mediator: invoke the selected endpoint tool."""

    def __init__(self, endpoints, timeout):
        self.endpoints = endpoints
        self.timeout = timeout

    async def mediate(self, ctx: MessageContext) -> None:
        endpoint = self.endpoints[ctx.properties["endpoint"]]
        result = await asyncio.wait_for(
            endpoint.session.call_tool(ctx.properties["tool"], ctx.body),
            self.timeout,
        )
        if result.isError:
            raise ValueError(result.content[0].text)
        ctx.body = result.structuredContent or json.loads(result.content[0].text)


class FaultMediator(Mediator):
    """Last step of the fault sequence. Raise once and stop."""

    async def mediate(self, ctx: MessageContext) -> None:
        exc = ctx.fault or RuntimeError("unknown fault")
        raise RuntimeError(f"Fault sequence [{ctx.action}]: {exc}") from exc


class Bus:
    """In-process Synapse engine used by the two agents."""

    def __init__(self, endpoints, timeout=DEFAULT_TIMEOUT):
        self.endpoints = {
            name: value if isinstance(value, Endpoint) else Endpoint(name, value)
            for name, value in endpoints.items()
        }
        self.logs = []
        fault = Sequence("fault", [
            LogMediator(self, "fault"),
            FaultMediator(),
        ])
        self.sequence = Sequence("in", [
            LogMediator(self, "in"),
            ContentBasedRouter(ROUTES),
            LogMediator(self, "route"),
            TransformMediator(),
            LogMediator(self, "transform"),
            SendMediator(self.endpoints, timeout),
        ], fault=fault)

    async def request(self, action, **data):
        ctx = MessageContext(action, dict(data))
        await self.sequence.mediate(ctx)
        return ctx.body


def _diagnostic(ctx: MessageContext) -> str:
    """Build a log field list that cannot carry a payload or a secret."""
    fields = [f"action={_token(ctx.action)}"]
    for key in ("endpoint", "tool"):
        if key in ctx.properties:
            fields.append(f"{key}={_token(ctx.properties[key])}")
    size = ctx.body.get("size")
    if type(size) is int:
        fields.append(f"size={size}")
    code = ctx.properties.get("ERROR_CODE")
    if code:
        fields.append(f"code={_token(code)}")
    return " ".join(fields)


def _token(value) -> str:
    text = str(value).replace("\n", " ").replace("\r", " ")
    return text[:80]

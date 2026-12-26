# Study room | SOA 810102575

Simplified Apache Synapse mediation for a study-room booking. Two agents negotiate through an in-process message bus. The bus calls two independent MCP servers over stdio.

Python 3.12. The only dependency is `mcp==1.29.0`.

## Architecture

`CalendarAgent` requests the hours where every member is free, then proposes the hour nearest 10 (an earlier hour wins a tie). `RoomAgent` requests rooms that fit the group and books the smallest one. Both agents call `Bus.request`. With Ali, Sara, and Mina the local policy rejects 10 and books room C at 9.

The in-sequence in `mediation.py` is:

1. Log mediator
2. Content-based router (`free`, `find`, `book`)
3. Log mediator
4. Transform mediator (`members` becomes the distinct `size`)
5. Log mediator
6. Send mediator (MCP endpoint, 10 second timeout)

A mediator error sets `ERROR_CODE` and `ERROR_MESSAGE`, then runs the fault sequence once. The fault sequence logs and raises `RuntimeError: Fault sequence [<action>]: ...`. It does not call itself again. A service reply of `{"ok": false}` is a normal result, not a fault.

| Synapse concept | Implementation |
|---|---|
| Message context | `MessageContext` |
| Mediator | `Mediator` and the concrete mediators |
| Sequence | `Sequence` |
| Endpoint | `Endpoint` (one MCP session) |
| Content-based routing | `ContentBasedRouter` |
| Message transformation | `TransformMediator` |
| Log mediator | `LogMediator` |
| Fault sequence | fault `Sequence` and `FaultMediator` |

`calendar_service.py` serves `availability`. `room_service.py` serves `offers` and `reserve`. Bookings last for that server process only. `connect()` in `main.py` starts both servers with the current Python interpreter.

Diagnostic mediation lines go to stderr. They include the step, action, endpoint, tool, numeric size, and error code. They omit payloads, names, and credentials. The negotiation trace stays on stdout.

If `SOA_MODEL` is unset, both agents use the local policy and make no network call. Set `SOA_MODEL` to a chat model id and `SOA_KEY` to your API key to let the model choose an index. `SOA_URL` overrides the chat-completions endpoint (OpenRouter by default). Only the candidate list and the selection goal are sent. The model must return one integer index. Do not commit credentials.

## Run

From this directory on macOS or Linux:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
.venv/bin/python main.py
.venv/bin/python -m unittest discover -v
```

## WSO2 Micro Integrator

`study.xml` is a separate ping API. Copy it into `$MI_HOME/repository/deployment/server/synapse-configs/default/api/` (create the directory if needed). Start Micro Integrator 4.4.0 with JDK 21:

```bash
cd "$MI_HOME"
sh bin/micro-integrator.sh
```

From another terminal: `curl -i http://127.0.0.1:8290/study/ping`

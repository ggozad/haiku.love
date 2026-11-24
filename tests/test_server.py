import asyncio
import gc
import json
import time
from collections.abc import AsyncIterator, Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from typing import Any, Literal

import pytest
from ag_ui.core import RunAgentInput
from pydantic_ai.exceptions import ModelHTTPError
from pydantic_ai.messages import (
    ModelMessage,
    ModelRequest,
    ModelResponse,
    TextPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.models import Model
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, FunctionModel
from pydantic_monty import AsyncMonty
from starlette.applications import Starlette
from starlette.exceptions import HTTPException
from starlette.testclient import TestClient

from haiku.love.app import App, validation_errors
from haiku.love.builder import EXAMPLE, builder, chat_model
from haiku.love.chat import ChatDeps, chat_agent
from haiku.love.config import load_config
from haiku.love.express import to_reply
from haiku.love.server import (
    MAX_REPLY,
    create_app,
    main,
    start_turn,
    with_keepalive,
)
from haiku.love.sessions import Sessions

ROOT = Path(__file__).parent.parent
DRAFTED = {**EXAMPLE, "data": {"draft": "x", "items": []}}
Output = Literal["tool", "native", "express"]


def run_input(
    session: str,
    text: str,
    history: list[dict[str, Any]] | None = None,
    run: str = "r1",
    **extra: Any,
) -> dict[str, Any]:
    """An AG-UI run input on a session: the history the client holds, then a new user message."""
    return {
        "threadId": session,
        "runId": run,
        "messages": [
            *(history or []),
            {"id": f"u-{run}", "role": "user", "content": text},
        ],
        "state": {},
        "tools": [],
        "context": [],
        "forwardedProps": {},
        **extra,
    }


@pytest.fixture
def client_for(tmp_path: Path) -> Iterator[Any]:
    clients: list[TestClient] = []

    def make(
        talk: Model, build: Model, output: Output = "tool", **options: Any
    ) -> TestClient:
        client = TestClient(
            create_app(talk, build, output, tmp_path / "s.db", **options)
        )
        client.__enter__()
        clients.append(client)
        return client

    yield make
    for client in clients:
        client.__exit__(None, None, None)


def new_session(client: TestClient) -> str:
    return client.post("/api/sessions").json()["id"]


def store_of(client: TestClient) -> Sessions:
    app = client.app
    assert isinstance(app, Starlette)
    return app.state.sessions


def events(client: TestClient, body: dict[str, Any]) -> list[dict[str, Any]]:
    response = client.post(
        "/v1/chat/stream", json=body, headers={"accept": "text/event-stream"}
    )
    assert response.status_code == 200, response.text
    return [
        json.loads(line.removeprefix("data: "))
        for line in response.text.splitlines()
        if line.startswith("data: ")
    ]


def snapshots(got: list[dict[str, Any]]) -> list[Any]:
    return [e["snapshot"] for e in got if e["type"] == "STATE_SNAPSHOT"]


def apps(got: list[dict[str, Any]]) -> list[Any]:
    return [snapshot["app"] for snapshot in snapshots(got)]


def user_prompts(messages: list[ModelMessage]) -> list[str]:
    return [
        part.content
        for message in messages
        if isinstance(message, ModelRequest)
        for part in message.parts
        if isinstance(part, UserPromptPart) and isinstance(part.content, str)
    ]


def test_a_turn_is_committed_before_the_run_finishes(
    client_for: Any, chat_replying: Any, builder_replying: Any
) -> None:
    talk, _ = chat_replying(["A todo list."], "Here is your todo list.")
    build, _ = builder_replying("tool", EXAMPLE)
    client = client_for(talk, build)
    session = new_session(client)

    got = events(client, run_input(session, "A todo list."))

    types = [e["type"] for e in got]
    built, committed = snapshots(got)
    assert built == committed
    assert built["app"] == EXAMPLE
    assert types[-2:] == ["STATE_SNAPSHOT", "RUN_FINISHED"]
    stored = client.get(f"/api/sessions/{session}").json()
    assert stored["state"] == committed
    assert stored["runs"] == ["r1"]
    assert stored["in_flight_run_id"] is None
    assert stored["title"] == "A todo list."
    roles = [m["role"] for m in stored["messages"]]
    assert roles == ["user", "assistant", "tool", "assistant"]
    assert stored["messages"][0]["id"] == "u-r1"
    assert stored["messages"][-1]["content"] == "Here is your todo list."


def test_a_built_app_arrives_before_the_reply_about_it(
    client_for: Any, chat_replying: Any, builder_replying: Any
) -> None:
    talk, _ = chat_replying(["A todo list."], "Here is your todo list.")
    build, _ = builder_replying("tool", EXAMPLE)
    client = client_for(talk, build)

    got = events(client, run_input(new_session(client), "A todo list."))

    types = [e["type"] for e in got]
    assert types.index("STATE_SNAPSHOT") < types.index("TEXT_MESSAGE_CONTENT")


def test_builds_in_one_response_send_their_apps_in_order(
    client_for: Any, chat_replying: Any, builder_replying: Any
) -> None:
    talk, _ = chat_replying(["A todo list.", "A drafted todo list."], "Done.")
    build, _ = builder_replying("tool", EXAMPLE, DRAFTED)
    client = client_for(talk, build)

    got = events(client, run_input(new_session(client), "Two apps."))

    assert apps(got) == [EXAMPLE, DRAFTED, DRAFTED]


def test_a_later_turn_takes_the_history_and_state_from_the_store(
    client_for: Any, chat_replying: Any, builder_replying: Any
) -> None:
    talk, said = chat_replying(["A todo list."], "Built.", "It keeps a list.")
    build, _ = builder_replying("tool", EXAMPLE)
    client = client_for(talk, build)
    session = new_session(client)
    events(client, run_input(session, "A todo list."))
    stored = client.get(f"/api/sessions/{session}").json()["messages"]
    forged = [{**m, "content": "forged"} if m["role"] == "user" else m for m in stored]

    got = events(
        client,
        run_input(session, "What does it do?", forged, "r2", state={"app": DRAFTED}),
    )

    assert user_prompts(said[2]) == ["A todo list.", "What does it do?"]
    assert apps(got) == [EXAMPLE]
    assert client.get(f"/api/sessions/{session}").json()["runs"] == ["r1", "r2"]


def test_a_turn_shows_the_agent_the_live_data_and_keeps_presses_made_during_it(
    client_for: Any, builder_replying: Any
) -> None:
    seen: list[str | None] = []
    live: dict[str, Any] = {}

    async def stream(
        messages: list[ModelMessage], info: AgentInfo
    ) -> AsyncIterator[str | dict[int, DeltaToolCall]]:
        seen.append(info.instructions)
        if len(seen) == 1:
            yield {0: DeltaToolCall("change_app", '{"request": "A todo list."}')}
            return
        if len(seen) == 3:
            await live["store"].write_live(
                live["session"],
                live["app_id"],
                None,
                [{"id": "p2", "action": "add", "context": {}}],
            )
        yield "Done."

    build, _ = builder_replying("tool", EXAMPLE)
    client = client_for(FunctionModel(stream_function=stream), build)
    session = new_session(client)
    events(client, run_input(session, "A todo list."))
    stored = client.get(f"/api/sessions/{session}").json()
    app_id = stored["state"]["app_id"]
    live.update(store=store_of(client), session=session, app_id=app_id)
    client.put(
        f"/api/sessions/{session}/live/{app_id}",
        json={
            "data": {"draft": "", "items": [{"text": "milk", "done": False}]},
            "presses": [{"id": "p1", "action": "add", "context": {"text": "milk"}}],
        },
    )

    events(client, run_input(session, "What did I do?", stored["messages"], "r2"))

    instructions = seen[2]
    assert instructions is not None
    assert '"items": [{"text": "milk", "done": false}]' in instructions
    assert 'the user pressed: add {"text": "milk"}.' in instructions
    portal = client.portal
    assert portal is not None
    left = portal.call(store_of(client).live, session, app_id)
    assert [p["context"] for p in left["presses"]] == [{}]


def test_a_later_turn_edits_the_stored_app_in_the_routes_format(
    client_for: Any, chat_replying: Any, builder_replying: Any
) -> None:
    talk, _ = chat_replying(["A todo list."], "Built.", ["Keep the draft."], "Changed.")
    build, built = builder_replying("express", EXAMPLE, DRAFTED)
    client = client_for(talk, build, "express")
    session = new_session(client)
    events(client, run_input(session, "A todo list."))
    stored = client.get(f"/api/sessions/{session}").json()["messages"]

    got = events(client, run_input(session, "Keep the draft.", stored, "r2"))

    assert to_reply(EXAMPLE) in user_prompts(built[1])[0]
    assert apps(got)[-1] == DRAFTED


def test_a_quiet_run_keeps_its_stream_alive(tmp_path: Path, chat_replying: Any) -> None:
    talk, _ = chat_replying(["A todo list."], "Done.")

    async def slow(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        await asyncio.sleep(0.3)
        return ModelResponse(
            parts=[ToolCallPart(info.output_tools[0].name, json.dumps(EXAMPLE))]
        )

    app = create_app(
        talk, FunctionModel(slow), "tool", tmp_path / "s.db", keepalive=0.05
    )
    with TestClient(app) as client:
        session = new_session(client)
        response = client.post(
            "/v1/chat/stream",
            json=run_input(session, "A todo list."),
            headers={"accept": "text/event-stream"},
        )

    assert ": keepalive\n\n" in response.text
    assert '"type":"RUN_FINISHED"' in response.text


def test_a_failed_run_stores_nothing_and_releases_the_session(
    client_for: Any, builder_replying: Any
) -> None:
    async def broken(
        messages: list[ModelMessage], info: AgentInfo
    ) -> AsyncIterator[str]:
        raise RuntimeError("the model server went away")
        yield ""

    build, _ = builder_replying("tool")
    client = client_for(FunctionModel(stream_function=broken), build)
    session = new_session(client)

    got = events(client, run_input(session, "A todo list."))

    assert got[-1]["type"] == "RUN_ERROR"
    stored = client.get(f"/api/sessions/{session}").json()
    assert stored["messages"] == []
    assert stored["runs"] == []
    assert stored["in_flight_run_id"] is None


def test_a_held_session_refuses_a_run(
    client_for: Any, chat_replying: Any, builder_replying: Any
) -> None:
    talk, said = chat_replying()
    build, _ = builder_replying("tool")
    client = client_for(talk, build)
    session = new_session(client)
    store_of(client).admit(session, "other")

    response = client.post("/v1/chat/stream", json=run_input(session, "Hi."))

    assert response.status_code == 409
    assert said == []
    assert store_of(client).in_flight(session) == "other"


def repeated_run(body: dict[str, Any], stored: list[Any]) -> dict[str, Any]:
    again = {"id": "u-again", "role": "user", "content": "Again."}
    return {**body, "messages": [*stored, again]}


def two_new_messages(body: dict[str, Any], stored: list[Any]) -> dict[str, Any]:
    extra = {"id": "x", "role": "user", "content": "a"}
    return {**body, "runId": "r2", "messages": [*stored, extra, *body["messages"]]}


def not_the_users(body: dict[str, Any], stored: list[Any]) -> dict[str, Any]:
    extra = {"id": "x", "role": "assistant", "content": "a"}
    return {**body, "runId": "r2", "messages": [*stored, extra]}


@pytest.mark.parametrize("change", [repeated_run, two_new_messages, not_the_users])
def test_a_run_needs_one_new_user_message_under_a_new_run_id(
    client_for: Any, chat_replying: Any, builder_replying: Any, change: Any
) -> None:
    talk, said = chat_replying("Hello.")
    build, _ = builder_replying("tool")
    client = client_for(talk, build)
    session = new_session(client)
    events(client, run_input(session, "Hi."))
    stored = client.get(f"/api/sessions/{session}").json()["messages"]

    response = client.post(
        "/v1/chat/stream", json=change(run_input(session, "Again."), stored)
    )

    assert response.status_code == 400
    assert len(said) == 1
    assert store_of(client).in_flight(session) is None


def test_a_run_on_an_unknown_session_is_refused(
    client_for: Any, chat_replying: Any, builder_replying: Any
) -> None:
    talk, _ = chat_replying()
    build, _ = builder_replying("tool")
    client = client_for(talk, build)

    response = client.post("/v1/chat/stream", json=run_input("nope", "Hi."))

    assert response.status_code == 404
    assert store_of(client).in_flight("nope") is None


@pytest.mark.parametrize("body", ["not json", "{}"])
def test_a_malformed_run_is_refused(
    client_for: Any, chat_replying: Any, builder_replying: Any, body: str
) -> None:
    talk, said = chat_replying()
    build, _ = builder_replying("tool")

    response = client_for(talk, build).post(
        "/v1/chat/stream", content=body, headers={"content-type": "application/json"}
    )

    assert response.status_code == 422
    assert said == []


@pytest.fixture
async def store(tmp_path: Path) -> AsyncIterator[Sessions]:
    sessions = Sessions(tmp_path / "s.db")
    yield sessions
    await sessions.aclose()


def held_chat(gate: asyncio.Event) -> FunctionModel:
    """A chat model that finishes its reply only once `gate` is set."""

    async def stream(
        messages: list[ModelMessage], info: AgentInfo
    ) -> AsyncIterator[str | dict[int, DeltaToolCall]]:
        yield "Thinking"
        await gate.wait()
        yield " done."

    return FunctionModel(stream_function=stream)


def body_for(session: str, **change: Any) -> RunAgentInput:
    return RunAgentInput.model_validate({**run_input(session, "Hi."), **change})


async def test_a_run_cancelled_before_it_completes_stores_nothing(
    pool: AsyncMonty, store: Sessions, builder_replying: Any
) -> None:
    session = (await store.create())["id"]
    build, _ = builder_replying("tool")
    deps = ChatDeps(pool=pool, builder=builder(build))
    talk = chat_agent(held_chat(asyncio.Event()))
    _, turn = await start_turn(store, talk, deps, body_for(session), None)

    async for event in turn:
        if event.type == "TEXT_MESSAGE_CONTENT":
            break
    await turn.aclose()

    stored = await store.get(session)
    assert stored["messages"] == []
    assert stored["runs"] == []
    assert store.in_flight(session) is None


async def test_leaving_during_the_commit_does_not_undo_it(
    pool: AsyncMonty, tmp_path: Path, chat_replying: Any, builder_replying: Any
) -> None:
    landing = asyncio.Event()

    class SlowStore(Sessions):
        async def commit_turn(
            self,
            session_id: str,
            run_id: str,
            user_message: dict[str, Any],
            new_messages: list[dict[str, Any]],
            state: dict[str, Any],
            seen: int = 0,
        ) -> None:
            await landing.wait()
            await super().commit_turn(
                session_id, run_id, user_message, new_messages, state, seen
            )

    slow = SlowStore(tmp_path / "slow.db")
    session = (await slow.create())["id"]
    talk, _ = chat_replying("Hello.")
    build, _ = builder_replying("tool")
    deps = ChatDeps(pool=pool, builder=builder(build))
    _, turn = await start_turn(slow, chat_agent(talk), deps, body_for(session), None)

    async def consume() -> None:
        async for _ in turn:
            pass

    consumer = asyncio.create_task(consume())
    while not slow.committing(session, "r1"):
        await asyncio.sleep(0.01)
    consumer.cancel()
    assert slow.in_flight(session) == "r1"
    landing.set()
    while slow.in_flight(session) is not None:
        await asyncio.sleep(0.01)

    assert (await slow.get(session))["runs"] == ["r1"]
    await slow.aclose()


async def test_a_turn_never_streamed_releases_the_session(
    pool: AsyncMonty, store: Sessions, chat_replying: Any, builder_replying: Any
) -> None:
    session = (await store.create())["id"]
    talk, _ = chat_replying("Hello.")
    build, _ = builder_replying("tool")
    deps = ChatDeps(pool=pool, builder=builder(build))
    _, turn = await start_turn(store, chat_agent(talk), deps, body_for(session), None)
    assert store.in_flight(session) == "r1"

    del turn
    gc.collect()

    assert store.in_flight(session) is None


async def test_a_refused_turn_releases_the_session(
    pool: AsyncMonty, store: Sessions, chat_replying: Any, builder_replying: Any
) -> None:
    session = (await store.create())["id"]
    talk, _ = chat_replying()
    build, _ = builder_replying("tool")
    deps = ChatDeps(pool=pool, builder=builder(build))

    with pytest.raises(HTTPException):
        await start_turn(
            store, chat_agent(talk), deps, body_for(session, messages=[]), None
        )

    assert store.in_flight(session) is None


def test_the_server_serves_the_sessions(
    client_for: Any, chat_replying: Any, builder_replying: Any
) -> None:
    talk, _ = chat_replying()
    build, _ = builder_replying("tool")
    client = client_for(talk, build)

    created = client.post("/api/sessions").json()

    assert client.get("/api/sessions").json()["sessions"] == [created]


def test_an_unknown_model_is_refused_at_startup(
    capsys: pytest.CaptureFixture[str],
) -> None:
    with pytest.raises(SystemExit):
        main(["--model", "nope"])

    assert "unknown model 'nope'" in capsys.readouterr().err


@pytest.mark.vcr()
async def test_qwen_builds_a_valid_counter_through_the_chat(
    pool: AsyncMonty, client_for: Any, allow_model_requests: None
) -> None:
    config = load_config(ROOT / "haiku.love.yaml").models["qwen"]
    qwen = chat_model(config)
    client = client_for(qwen, qwen, config.output)
    session = new_session(client)

    got = events(
        client, run_input(session, "A counter with buttons to add and subtract one.")
    )

    app = App.model_validate(snapshots(got)[-1]["app"])
    assert await validation_errors(pool, app) == []


async def test_closing_a_kept_alive_stream_closes_its_source() -> None:
    closed: list[bool] = []

    async def source() -> AsyncIterator[str]:
        try:
            yield "data: one\n\n"
            await asyncio.Event().wait()
        finally:
            closed.append(True)

    stream = with_keepalive(source(), 10.0)
    assert await anext(stream) == "data: one\n\n"

    await stream.aclose()

    assert closed == [True]


async def test_cancelling_a_kept_alive_stream_mid_wait_closes_its_source() -> None:
    closed: list[bool] = []

    async def source() -> AsyncIterator[str]:
        try:
            await asyncio.Event().wait()
            yield "never"
        finally:
            closed.append(True)

    stream = with_keepalive(source(), 0.01)

    async def consume() -> None:
        async for _ in stream:
            pass

    consumer = asyncio.create_task(consume())
    await asyncio.sleep(0.05)
    consumer.cancel()
    with pytest.raises(asyncio.CancelledError):
        await consumer

    assert closed == [True]


def test_the_browser_answers_the_steps_of_use_app(
    client_for: Any, builder_replying: Any
) -> None:
    returned: list[str] = []

    async def stream(
        messages: list[ModelMessage], info: AgentInfo
    ) -> AsyncIterator[str | dict[int, DeltaToolCall]]:
        last = messages[-1]
        if isinstance(last, ModelRequest) and isinstance(last.parts[0], ToolReturnPart):
            returned.append(str(last.parts[0].content))
            yield "Done."
            return
        yield {0: DeltaToolCall("use_app", '{"steps": [{"press": "add"}]}')}

    build, _ = builder_replying("tool")
    client = client_for(FunctionModel(stream_function=stream), build)
    session = new_session(client)
    store = store_of(client)
    portal = client.portal
    assert portal is not None
    first = {"id": "u0", "role": "user", "content": "A todo list."}
    portal.call(
        store.commit_turn, session, "r0", first, [], {"app": EXAMPLE, "app_id": "a1"}
    )

    asked: list[dict[str, Any]] = []
    with client.stream(
        "POST",
        "/v1/chat/stream",
        json=run_input(session, "Add one.", [first]),
        headers={"accept": "text/event-stream"},
    ) as response:
        for line in response.iter_lines():
            if not line.startswith("data: "):
                continue
            event = json.loads(line.removeprefix("data: "))
            if event["type"] == "CUSTOM" and event["name"] == "app_steps":
                asked.append(event["value"])
                answered = client.post(
                    f"/api/sessions/{session}/steps/{event['value']['command']}",
                    json={"start": {"n": 0}, "states": [{"n": 1}]},
                )
                assert answered.status_code == 204

    [steps] = asked
    assert (steps["app_id"], steps["steps"]) == ("a1", [{"press": "add"}])
    assert returned == ['The app started with: {"n": 0}\nAfter step 1: {"n": 1}']


def test_an_answer_no_command_waits_for_is_refused(
    client_for: Any, chat_replying: Any, builder_replying: Any
) -> None:
    talk, _ = chat_replying("Hi.")
    build, _ = builder_replying("tool")
    client = client_for(talk, build)
    session = new_session(client)

    unknown = client.post(
        f"/api/sessions/{session}/steps/c1", json={"start": {}, "states": []}
    )
    malformed = client.post(f"/api/sessions/{session}/steps/c1", json={"start": 1})

    assert unknown.status_code == 404
    assert malformed.status_code == 422


FILES_APP = {**EXAMPLE, "grants": {"files": True}}


def stored_with_file(client: TestClient) -> tuple[str, dict[str, Any]]:
    """A session showing FILES_APP as a1, whose files f1 hold a.txt."""
    session = new_session(client)
    store = store_of(client)
    portal = client.portal
    assert portal is not None
    first = {"id": "u0", "role": "user", "content": "Notes."}
    state = {"app": FILES_APP, "app_id": "a1", "files_id": "f1"}
    portal.call(store.commit_turn, session, "r0", first, [], state)
    portal.call(store.write_file, session, "f1", "a.txt", "old")
    return session, first


def starting_over() -> FunctionModel:
    """A chat that starts over, then uses the app, then says it is done."""

    async def stream(
        messages: list[ModelMessage], info: AgentInfo
    ) -> AsyncIterator[str | dict[int, DeltaToolCall]]:
        last = messages[-1]
        calls = sum(
            isinstance(part, ToolReturnPart)
            for message in messages
            if isinstance(message, ModelRequest)
            for part in message.parts
        )
        if calls == 0 and isinstance(last, ModelRequest):
            yield {
                0: DeltaToolCall(
                    "change_app", '{"request": "Notes.", "start_over": true}'
                )
            }
        elif calls == 1:
            yield {0: DeltaToolCall("use_app", '{"steps": [{"press": "add"}]}')}
        else:
            yield "Done."

    return FunctionModel(stream_function=stream)


def test_a_start_over_to_the_same_app_gives_it_new_files(
    client_for: Any, builder_replying: Any
) -> None:
    build, _ = builder_replying("tool", FILES_APP)
    client = client_for(starting_over(), build)
    session, first = stored_with_file(client)
    files = f"/api/sessions/{session}/files"
    during: dict[str, int] = {}

    with client.stream(
        "POST",
        "/v1/chat/stream",
        json=run_input(session, "Start over.", [first]),
        headers={"accept": "text/event-stream"},
    ) as response:
        for line in response.iter_lines():
            if not line.startswith("data: "):
                continue
            event = json.loads(line.removeprefix("data: "))
            if event["type"] == "CUSTOM" and event["name"] == "app_steps":
                new = event["value"]["app_id"]
                during["stale"] = client.get(f"{files}/a.txt?app=a1").status_code
                during["empty"] = client.get(f"{files}/a.txt?app={new}").status_code
                during["write"] = client.put(
                    f"{files}/b.txt?app={new}", content="new"
                ).status_code
                client.post(
                    f"/api/sessions/{session}/steps/{event['value']['command']}",
                    json={"start": {}, "states": [{}]},
                )

    assert during == {"stale": 409, "empty": 404, "write": 204}
    state = client.get(f"/api/sessions/{session}").json()["state"]
    assert state["app"] == FILES_APP
    assert (state["app_id"], state["files_id"]) != ("a1", "f1")
    assert client.get(f"{files}?app={state['app_id']}").json() == {
        "files": {"b.txt": "new"}
    }
    portal = client.portal
    assert portal is not None
    assert portal.call(store_of(client).files, session, "f1") == {}


def test_a_stopped_start_over_keeps_the_old_app_and_its_files(
    client_for: Any, builder_replying: Any
) -> None:
    build, _ = builder_replying("tool", FILES_APP)
    client = client_for(starting_over(), build)
    session, first = stored_with_file(client)
    files = f"/api/sessions/{session}/files"
    new = ""

    with client.stream(
        "POST",
        "/v1/chat/stream",
        json=run_input(session, "Start over.", [first]),
        headers={"accept": "text/event-stream"},
    ) as response:
        for line in response.iter_lines():
            if line.startswith("data: ") and '"app_steps"' in line:
                new = json.loads(line.removeprefix("data: "))["value"]["app_id"]
                client.put(f"{files}/b.txt?app={new}", content="new")
                break

    store = store_of(client)
    for _ in range(100):
        if store.in_flight(session) is None:
            break
        time.sleep(0.02)
    assert store.in_flight(session) is None
    assert client.get(f"{files}/a.txt?app=a1").text == "old"
    assert client.get(f"{files}/b.txt?app={new}").status_code == 409


def test_an_edit_keeps_the_files_and_shows_them_to_the_agent(
    client_for: Any, builder_replying: Any
) -> None:
    seen: list[str | None] = []

    async def stream(
        messages: list[ModelMessage], info: AgentInfo
    ) -> AsyncIterator[str | dict[int, DeltaToolCall]]:
        seen.append(info.instructions)
        if len(seen) == 1:
            yield {0: DeltaToolCall("change_app", '{"request": "Add a title."}')}
            return
        yield "Done."

    edited = {**FILES_APP, "data": {"draft": "", "items": [], "title": ""}}
    build, _ = builder_replying("tool", edited)
    client = client_for(FunctionModel(stream_function=stream), build)
    session, first = stored_with_file(client)

    events(client, run_input(session, "Add a title.", [first]))

    state = client.get(f"/api/sessions/{session}").json()["state"]
    assert state["files_id"] == "f1"
    assert state["app_id"] != "a1"
    read = client.get(f"/api/sessions/{session}/files/a.txt?app={state['app_id']}")
    assert read.text == "old"
    assert all(
        s is not None and "- a.txt, 3 bytes, starting:\n  old" in s for s in seen
    )


@pytest.fixture
def text_server() -> Iterator[str]:
    """A server on 127.0.0.1 answering every GET with text, and /missing with 404: its origin."""

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            status, body = (404, b"no") if self.path == "/missing" else (200, b"Sunny")
            self.send_response(status)
            self.send_header("content-type", "text/plain")
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: Any) -> None:
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as httpd:
        Thread(target=httpd.serve_forever, daemon=True).start()
        yield f"http://127.0.0.1:{httpd.server_address[1]}"
        httpd.shutdown()


def replying(text: str) -> FunctionModel:
    def respond(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        return ModelResponse(parts=[TextPart(text)])

    return FunctionModel(respond)


@pytest.fixture
def hosting(tmp_path: Path, chat_replying: Any, builder_replying: Any) -> Iterator[Any]:
    """A server with an app on a session, granted `grants`: the client and the session."""
    clients: list[TestClient] = []

    def make(grants: dict[str, Any], **options: Any) -> tuple[TestClient, str]:
        talk, _ = chat_replying("Hi.")
        build, _ = builder_replying("tool")
        client = TestClient(
            create_app(talk, build, "tool", tmp_path / "s.db", **options)
        )
        client.__enter__()
        clients.append(client)
        session = new_session(client)
        portal = client.portal
        assert portal is not None
        state = {"app": {**EXAMPLE, "grants": grants}, "app_id": "a1", "files_id": "f1"}
        first = {"id": "u0", "role": "user", "content": "An app."}
        portal.call(store_of(client).commit_turn, session, "r0", first, [], state)
        return client, session

    yield make
    for client in clients:
        client.__exit__(None, None, None)


def test_a_fetch_comes_back_with_the_body(hosting: Any, text_server: str) -> None:
    client, session = hosting({"fetch": [text_server]}, fetch_allow=["127.0.0.1"])

    response = client.post(
        f"/api/sessions/{session}/fetch",
        json={"app_id": "a1", "url": f"{text_server}/today"},
    )

    assert (response.status_code, response.json()) == (200, {"body": "Sunny"})


@pytest.mark.parametrize(
    "grants, allow, path, status, error",
    [
        ({}, ["127.0.0.1"], "/today", 403, "PermissionError"),
        (
            {"fetch": ["https://other.example"]},
            ["127.0.0.1"],
            "/today",
            403,
            "PermissionError",
        ),
        ("granted", [], "/today", 403, "PermissionError"),
        ("granted", ["127.0.0.1"], "/missing", 502, "ConnectionError"),
    ],
    ids=["not granted fetch", "an origin not granted", "loopback", "a failed status"],
)
def test_a_fetch_that_fails_names_the_exception_for_the_handler(
    hosting: Any,
    text_server: str,
    grants: Any,
    allow: list[str],
    path: str,
    status: int,
    error: str,
) -> None:
    granted = {"fetch": [text_server]} if grants == "granted" else grants
    client, session = hosting(granted, fetch_allow=allow)

    response = client.post(
        f"/api/sessions/{session}/fetch",
        json={"app_id": "a1", "url": f"{text_server}{path}"},
    )

    assert response.status_code == status
    assert response.json()["error"] == error


def test_a_fetch_that_takes_too_long_is_a_timeout(hosting: Any) -> None:
    async def slow(host: str, port: int) -> str:
        await asyncio.sleep(1)
        return "93.184.215.14"

    client, session = hosting(
        {"fetch": ["https://a.example"]}, resolve=slow, fetch_timeout=0.05
    )

    response = client.post(
        f"/api/sessions/{session}/fetch",
        json={"app_id": "a1", "url": "https://a.example/x"},
    )

    assert (response.status_code, response.json()["error"]) == (504, "TimeoutError")


@pytest.mark.parametrize("route", ["fetch", "complete"])
def test_a_host_call_for_another_app_is_refused(hosting: Any, route: str) -> None:
    client, session = hosting({"fetch": ["https://a.example"], "complete": True})

    response = client.post(
        f"/api/sessions/{session}/{route}",
        json={"app_id": "old", "url": "https://a.example/x", "prompt": "hi"},
    )

    assert (response.status_code, response.json()["error"]) == (409, "OSError")


@pytest.mark.parametrize(
    "body", [{"app_id": "a1"}, {"app_id": 1, "url": "x", "prompt": "x"}, [1]]
)
@pytest.mark.parametrize("route", ["fetch", "complete"])
def test_a_host_call_out_of_shape_is_refused(
    hosting: Any, route: str, body: Any
) -> None:
    client, session = hosting({})

    response = client.post(f"/api/sessions/{session}/{route}", json=body)

    assert (response.status_code, response.json()["error"]) == (400, "TypeError")


def test_complete_asks_the_app_model(hosting: Any) -> None:
    client, session = hosting({"complete": True}, complete=replying("Paris."))

    response = client.post(
        f"/api/sessions/{session}/complete",
        json={"app_id": "a1", "prompt": "The capital of France?"},
    )

    assert (response.status_code, response.json()) == (200, {"reply": "Paris."})


def test_complete_cuts_a_long_reply(hosting: Any) -> None:
    client, session = hosting(
        {"complete": True}, complete=replying("x" * (MAX_REPLY + 10))
    )

    response = client.post(
        f"/api/sessions/{session}/complete", json={"app_id": "a1", "prompt": "Go on."}
    )

    assert len(response.json()["reply"]) == MAX_REPLY


def test_complete_without_the_grant_is_refused(hosting: Any) -> None:
    client, session = hosting({}, complete=replying("no"))

    response = client.post(
        f"/api/sessions/{session}/complete", json={"app_id": "a1", "prompt": "hi"}
    )

    assert (response.status_code, response.json()["error"]) == (403, "PermissionError")


def test_complete_defaults_to_the_chat_model(hosting: Any) -> None:
    client, session = hosting({"complete": True})

    response = client.post(
        f"/api/sessions/{session}/complete", json={"app_id": "a1", "prompt": "hi"}
    )

    assert response.json() == {"reply": "Hi."}


def test_a_model_that_fails_is_a_connection_error(hosting: Any) -> None:
    def broken(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        raise ModelHTTPError(503, "m", "busy")

    client, session = hosting({"complete": True}, complete=FunctionModel(broken))

    response = client.post(
        f"/api/sessions/{session}/complete", json={"app_id": "a1", "prompt": "hi"}
    )

    assert (response.status_code, response.json()["error"]) == (502, "ConnectionError")


def test_a_model_that_takes_too_long_is_a_timeout(hosting: Any) -> None:
    async def slow(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        await asyncio.sleep(1)
        return ModelResponse(parts=[TextPart("late")])

    client, session = hosting(
        {"complete": True}, complete=FunctionModel(slow), complete_timeout=0.05
    )

    response = client.post(
        f"/api/sessions/{session}/complete", json={"app_id": "a1", "prompt": "hi"}
    )

    assert (response.status_code, response.json()["error"]) == (504, "TimeoutError")


def test_a_host_call_during_a_turn_goes_to_the_turns_app(
    client_for: Any, builder_replying: Any
) -> None:
    app = {**EXAMPLE, "grants": {"complete": True}}
    build, _ = builder_replying("tool", app)
    client = client_for(starting_over(), build, complete=replying("ok"))
    session, first = stored_with_file(client)
    during: dict[str, Any] = {}

    with client.stream(
        "POST",
        "/v1/chat/stream",
        json=run_input(session, "Start over.", [first]),
        headers={"accept": "text/event-stream"},
    ) as response:
        for line in response.iter_lines():
            if line.startswith("data: ") and '"app_steps"' in line:
                value = json.loads(line.removeprefix("data: "))["value"]
                for name, app_id in [("old", "a1"), ("new", value["app_id"])]:
                    during[name] = client.post(
                        f"/api/sessions/{session}/complete",
                        json={"app_id": app_id, "prompt": "hi"},
                    ).status_code
                client.post(
                    f"/api/sessions/{session}/steps/{value['command']}",
                    json={"start": {}, "states": [{}]},
                )

    assert during == {"old": 409, "new": 200}


def test_a_host_call_that_is_not_json_is_refused(hosting: Any) -> None:
    client, session = hosting({})

    response = client.post(f"/api/sessions/{session}/fetch", content=b"{")

    assert (response.status_code, response.json()["error"]) == (400, "TypeError")

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any, Literal

import pytest
from pydantic_ai.messages import ModelMessage, ModelRequest, UserPromptPart
from pydantic_ai.models import Model
from pydantic_monty import AsyncMonty
from starlette.testclient import TestClient

from haiku.love.app import App, validation_errors
from haiku.love.builder import EXAMPLE, chat_model
from haiku.love.config import load_config
from haiku.love.server import create_app, main

ROOT = Path(__file__).parent.parent
COUNTER_APP = {**EXAMPLE, "data": {"draft": "x", "items": []}}


def run_input(*texts: str, **extra: Any) -> dict[str, Any]:
    """An AG-UI run input: the user's messages, each answered by the assistant but the last."""
    messages: list[dict[str, Any]] = []
    for i, text in enumerate(texts):
        messages.append({"id": f"u{i}", "role": "user", "content": text})
        if i < len(texts) - 1:
            messages.append({"id": f"a{i}", "role": "assistant", "content": "Done."})
    return {
        "threadId": "thread",
        "runId": "run",
        "messages": messages,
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
        talk: Model,
        build: Model,
        output: Literal["tool", "native", "express"] = "tool",
    ) -> TestClient:
        client = TestClient(create_app(talk, build, output, tmp_path / "s.db"))
        client.__enter__()
        clients.append(client)
        return client

    yield make
    for client in clients:
        client.__exit__(None, None, None)


def events(client: TestClient, body: dict[str, Any]) -> list[dict[str, Any]]:
    response = client.post("/agent", json=body, headers={"accept": "text/event-stream"})
    assert response.status_code == 200
    return [
        json.loads(line.removeprefix("data: "))
        for line in response.text.splitlines()
        if line.startswith("data: ")
    ]


def user_prompts(messages: list[ModelMessage]) -> list[str]:
    return [
        part.content
        for message in messages
        if isinstance(message, ModelRequest)
        for part in message.parts
        if isinstance(part, UserPromptPart) and isinstance(part.content, str)
    ]


def test_a_built_app_arrives_before_the_reply_about_it(
    client_for: Any, chat_replying: Any, builder_replying: Any
) -> None:
    talk, _ = chat_replying(["A todo list."], "Here is your todo list.")
    build, _ = builder_replying("tool", EXAMPLE)

    got = events(client_for(talk, build), run_input("A todo list."))

    types = [e["type"] for e in got]
    assert [e["snapshot"] for e in got if e["type"] == "STATE_SNAPSHOT"] == [
        {"app": EXAMPLE}
    ]
    reply = [e for e in got if e["type"] == "TEXT_MESSAGE_CONTENT"]
    assert reply[-1]["delta"] == "Here is your todo list."
    assert types.index("STATE_SNAPSHOT") < types.index("TEXT_MESSAGE_CONTENT")
    assert types[-1] == "RUN_FINISHED"


def test_builds_in_one_response_send_their_apps_in_order(
    client_for: Any, chat_replying: Any, builder_replying: Any
) -> None:
    talk, _ = chat_replying(["A todo list.", "A draft todo list."], "Done.")
    build, _ = builder_replying("tool", EXAMPLE, COUNTER_APP)

    got = events(client_for(talk, build), run_input("Two apps."))

    assert [e["snapshot"] for e in got if e["type"] == "STATE_SNAPSHOT"] == [
        {"app": EXAMPLE},
        {"app": COUNTER_APP},
    ]


def test_the_chat_sees_the_conversation(
    client_for: Any, chat_replying: Any, builder_replying: Any
) -> None:
    talk, said = chat_replying("What should it count?")
    build, _ = builder_replying("tool")

    events(client_for(talk, build), run_input("A counter.", "Sheep."))

    assert user_prompts(said[0]) == ["A counter.", "Sheep."]


def test_the_clients_state_and_tools_stay_out_of_the_run(
    client_for: Any, chat_replying: Any, builder_replying: Any
) -> None:
    talk, _ = chat_replying(["A todo list."], "Done.")
    build, _ = builder_replying("tool", EXAMPLE)
    tool = {"name": "confirm", "description": "Ask the user.", "parameters": {}}
    body = run_input(
        "A todo list.", state={"app": COUNTER_APP, "other": 1}, tools=[tool]
    )

    got = events(client_for(talk, build), body)

    assert [e["snapshot"] for e in got if e["type"] == "STATE_SNAPSHOT"] == [
        {"app": EXAMPLE}
    ]


def test_a_run_not_ending_in_a_user_message_is_refused(
    client_for: Any, chat_replying: Any, builder_replying: Any
) -> None:
    talk, said = chat_replying()
    build, _ = builder_replying("tool")
    body = run_input("A counter.")
    body["messages"].append({"id": "a", "role": "assistant", "content": "Hi."})

    response = client_for(talk, build).post("/agent", json=body)

    assert response.status_code == 400
    assert said == []


@pytest.mark.parametrize("body", ["not json", "{}"])
def test_a_malformed_run_is_refused(
    client_for: Any, chat_replying: Any, builder_replying: Any, body: str
) -> None:
    talk, said = chat_replying()
    build, _ = builder_replying("tool")

    response = client_for(talk, build).post(
        "/agent", content=body, headers={"content-type": "application/json"}
    )

    assert response.status_code == 422
    assert said == []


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

    got = events(client, run_input("A counter with buttons to add and subtract one."))

    snapshots = [e for e in got if e["type"] == "STATE_SNAPSHOT"]
    assert len(snapshots) == 1
    app = App.model_validate(snapshots[0]["snapshot"]["app"])
    assert await validation_errors(pool, app) == []

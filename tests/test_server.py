import json
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Any, Literal

import pytest
from pydantic_ai import UnexpectedModelBehavior
from pydantic_ai.messages import ModelMessage, ModelRequest, UserPromptPart
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, FunctionModel
from pydantic_monty import AsyncMonty
from starlette.testclient import TestClient

from haiku.love.app import App, validation_errors
from haiku.love.builder import EXAMPLE, chat_model, prompt
from haiku.love.config import load_config
from haiku.love.express import to_reply
from haiku.love.server import create_app, main, rejection

Output = Literal["tool", "native", "express"]
ROUTES: list[Output] = ["tool", "native", "express"]
ROOT = Path(__file__).parent.parent

# A button whose action has no handler fails validation, not parsing.
NO_HANDLER = {**EXAMPLE, "handlers": {}}
NO_HANDLER_ERROR = "action 'add' has no handler"


def unparsable(output: Output) -> str:
    """A reply each route refuses before validation: Express without sections, JSON without handlers."""
    if output == "express":
        return "no sections here"
    return json.dumps({"data": {}, "components": []})


def replying(
    output: Output, *replies: dict[str, Any] | str
) -> tuple[FunctionModel, list[list[ModelMessage]]]:
    """A model streaming each reply in turn: an App as the route writes it, or raw text."""
    seen: list[list[ModelMessage]] = []

    async def stream(
        messages: list[ModelMessage], info: AgentInfo
    ) -> AsyncIterator[str | dict[int, DeltaToolCall]]:
        seen.append(messages)
        reply = replies[len(seen) - 1]
        if isinstance(reply, str):
            text = reply
        elif output == "express":
            text = to_reply(reply)
        else:
            text = json.dumps(reply)
        if output == "tool":
            yield {0: DeltaToolCall(info.output_tools[0].name, text)}
        else:
            yield text

    return FunctionModel(stream_function=stream), seen


def run_input(*texts: str, state: dict[str, Any] | None = None) -> dict[str, Any]:
    """An AG-UI run input: the user's messages, each answered by the assistant but the last."""
    messages: list[dict[str, Any]] = []
    for i, text in enumerate(texts):
        messages.append({"id": f"u{i}", "role": "user", "content": text})
        if i < len(texts) - 1:
            messages.append({"id": f"a{i}", "role": "assistant", "content": "Built."})
    return {
        "threadId": "thread",
        "runId": "run",
        "messages": messages,
        "state": state or {},
        "tools": [],
        "context": [],
        "forwardedProps": {},
    }


@pytest.fixture
def client_for() -> Iterator[Any]:
    clients: list[TestClient] = []

    def make(model: FunctionModel, output: Output, retries: int = 3) -> TestClient:
        client = TestClient(create_app(model, output, retries))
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


@pytest.mark.parametrize("output", ROUTES)
def test_a_valid_app_arrives_as_state(client_for: Any, output: Output) -> None:
    model, _ = replying(output, EXAMPLE)

    got = events(client_for(model, output), run_input("A todo list."))

    snapshots = [e for e in got if e["type"] == "STATE_SNAPSHOT"]
    assert snapshots == [{"type": "STATE_SNAPSHOT", "snapshot": {"app": EXAMPLE}}]
    assert got[-1]["type"] == "RUN_FINISHED"


@pytest.mark.parametrize("output", ROUTES)
def test_an_invalid_app_is_retried_with_its_errors(
    client_for: Any, output: Output
) -> None:
    model, seen = replying(output, NO_HANDLER, EXAMPLE)

    got = events(client_for(model, output), run_input("A todo list."))

    assert NO_HANDLER_ERROR in json.dumps([m.parts for m in seen[1]], default=str)
    assert any(e["type"] == "STATE_SNAPSHOT" for e in got)


@pytest.mark.parametrize("output", ROUTES)
def test_exhausted_retries_report_the_final_validation_errors(
    client_for: Any, output: Output
) -> None:
    model, _ = replying(output, unparsable(output), NO_HANDLER)

    got = events(client_for(model, output, retries=1), run_input("A todo list."))

    assert got[-1]["type"] == "RUN_ERROR"
    assert NO_HANDLER_ERROR in got[-1]["message"]


@pytest.mark.parametrize("output", ROUTES)
def test_exhausted_retries_report_the_final_parse_errors(
    client_for: Any, output: Output
) -> None:
    model, _ = replying(output, NO_HANDLER, unparsable(output))

    got = events(client_for(model, output, retries=1), run_input("A todo list."))

    assert got[-1]["type"] == "RUN_ERROR"
    assert NO_HANDLER_ERROR not in got[-1]["message"]
    assert "Exceeded maximum" not in got[-1]["message"]


@pytest.mark.parametrize("output", ROUTES)
def test_a_parse_error_without_retries_is_reported(
    client_for: Any, output: Output
) -> None:
    model, _ = replying(output, unparsable(output))

    got = events(client_for(model, output, retries=0), run_input("A todo list."))

    assert got[-1]["type"] == "RUN_ERROR"
    assert "Exceeded maximum" not in got[-1]["message"]


def test_each_run_sends_only_its_latest_message(client_for: Any) -> None:
    model, seen = replying("tool", EXAMPLE, EXAMPLE)
    client = client_for(model, "tool")

    events(client, run_input("A counter."))
    events(
        client,
        run_input("A counter.", "A todo list.", state={"app": EXAMPLE}),
    )

    assert [user_prompts(messages) for messages in seen] == [
        [prompt("A counter.", [])],
        [prompt("A todo list.", [])],
    ]


def test_a_run_without_a_user_message_is_refused(client_for: Any) -> None:
    model, seen = replying("tool")
    body = {**run_input("ignored"), "messages": []}

    response = client_for(model, "tool").post("/agent", json=body)

    assert response.status_code == 400
    assert seen == []


def test_an_unknown_model_is_refused_at_startup(
    capsys: pytest.CaptureFixture[str],
) -> None:
    with pytest.raises(SystemExit):
        main(["--model", "nope"])

    assert "unknown model 'nope'" in capsys.readouterr().err


def test_any_other_failure_keeps_its_own_message(client_for: Any) -> None:
    async def stream(
        messages: list[ModelMessage], info: AgentInfo
    ) -> AsyncIterator[str]:
        raise RuntimeError("the model server went away")
        yield ""

    client = client_for(FunctionModel(stream_function=stream), "tool")

    got = events(client, run_input("A todo list."))

    assert got[-1]["type"] == "RUN_ERROR"
    assert got[-1]["message"] == "the model server went away"


def test_an_exhausted_retry_without_a_known_cause_has_no_rejection() -> None:
    assert (
        rejection(UnexpectedModelBehavior("Exceeded maximum output retries (0)"))
        is None
    )


@pytest.mark.vcr()
async def test_qwen_builds_a_valid_counter_through_the_endpoint(
    pool: AsyncMonty, client_for: Any, allow_model_requests: None
) -> None:
    config = load_config(ROOT / "haiku.love.yaml").models["qwen"]
    client = client_for(chat_model(config), config.output)

    got = events(client, run_input("A counter with buttons to add and subtract one."))

    snapshots = [e for e in got if e["type"] == "STATE_SNAPSHOT"]
    assert len(snapshots) == 1
    app = App.model_validate(snapshots[0]["snapshot"]["app"])
    assert await validation_errors(pool, app) == []


def test_client_tools_do_not_reach_the_builder(client_for: Any) -> None:
    model, seen = replying("tool", EXAMPLE)
    tool = {"name": "confirm", "description": "Ask the user.", "parameters": {}}
    body = {**run_input("A todo list."), "tools": [tool]}

    got = events(client_for(model, "tool"), body)

    assert any(e["type"] == "STATE_SNAPSHOT" for e in got)
    assert len(seen) == 1


@pytest.mark.parametrize("body", ["not json", "{}"])
def test_a_malformed_run_is_refused(client_for: Any, body: str) -> None:
    model, seen = replying("tool")

    response = client_for(model, "tool").post(
        "/agent", content=body, headers={"content-type": "application/json"}
    )

    assert response.status_code == 422
    assert seen == []

import json
from collections.abc import AsyncIterator, Callable
from typing import Any, Literal

import pydantic_ai.models
import pytest
from pydantic_ai.messages import ModelMessage, ModelResponse, TextPart, ToolCallPart
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, FunctionModel
from pydantic_monty import AsyncMonty

from haiku.love.express import to_reply

setattr(pydantic_ai.models, "ALLOW_MODEL_REQUESTS", False)


@pytest.fixture
async def pool() -> AsyncIterator[AsyncMonty]:
    async with AsyncMonty() as pool:
        yield pool


@pytest.fixture
def allow_model_requests(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pydantic_ai.models, "ALLOW_MODEL_REQUESTS", True)


@pytest.fixture(scope="module")
def vcr_config() -> dict[str, list[str]]:
    return {"filter_headers": ["authorization"]}


Output = Literal["tool", "native", "express"]
# A builder's reply: an App as the route writes it, or raw text.
BuilderReply = dict[str, Any] | str
# A tool call in a chat turn: change_app's request, ("start over", request),
# or ("try", steps) for try_app.
ChatCall = (
    str
    | tuple[Literal["start over"], str]
    | tuple[Literal["try"], list[dict[str, Any]]]
)
# A chat turn: a text reply, or the change_app calls of one response.
ChatTurn = str | list[ChatCall]
Scripted = tuple[FunctionModel, list[list[ModelMessage]]]


@pytest.fixture
def builder_replying() -> Callable[..., Scripted]:
    """A builder model answering each request with the next reply, and the messages it saw."""

    def make(output: Output, *replies: BuilderReply) -> Scripted:
        seen: list[list[ModelMessage]] = []

        def respond(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
            seen.append(messages)
            reply = replies[len(seen) - 1]
            if isinstance(reply, str):
                text = reply
            elif output == "express":
                text = to_reply(reply)
            else:
                text = json.dumps(reply)
            if output == "tool":
                return ModelResponse(
                    parts=[ToolCallPart(info.output_tools[0].name, text)]
                )
            return ModelResponse(parts=[TextPart(text)])

        return FunctionModel(respond), seen

    return make


def tool_call(call: ChatCall) -> tuple[str, dict[str, Any]]:
    if isinstance(call, str):
        return "change_app", {"request": call}
    if call[0] == "try":
        return "try_app", {"steps": call[1]}
    return "change_app", {"request": call[1], "start_over": True}


@pytest.fixture
def chat_replying() -> Callable[..., Scripted]:
    """A chat model taking each turn in order, streamed or not, and the messages it saw."""

    def make(*turns: ChatTurn) -> Scripted:
        seen: list[list[ModelMessage]] = []

        def respond(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
            seen.append(messages)
            turn = turns[len(seen) - 1]
            if isinstance(turn, str):
                return ModelResponse(parts=[TextPart(turn)])
            return ModelResponse(
                parts=[
                    ToolCallPart(*tool_call(c), tool_call_id=f"b{i}")
                    for i, c in enumerate(turn)
                ]
            )

        async def stream(
            messages: list[ModelMessage], info: AgentInfo
        ) -> AsyncIterator[str | dict[int, DeltaToolCall]]:
            seen.append(messages)
            turn = turns[len(seen) - 1]
            if isinstance(turn, str):
                yield turn
                return
            calls = (tool_call(c) for c in turn)
            yield {
                i: DeltaToolCall(name, json.dumps(args), tool_call_id=f"b{i}")
                for i, (name, args) in enumerate(calls)
            }

        return FunctionModel(respond, stream_function=stream), seen

    return make

import asyncio
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any, Literal

import pytest
import yaml
from pydantic_ai import UnexpectedModelBehavior
from pydantic_ai.messages import (
    ModelMessage,
    ModelRequest,
    ModelResponse,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_monty import AsyncMonty

from haiku.love.app import CATALOG
from haiku.love.builder import EXAMPLE, builder, prompt, rejection
from haiku.love.chat import INSTRUCTIONS, ChatDeps, chat_agent

Output = Literal["tool", "native", "express"]
ROUTES: list[Output] = ["tool", "native", "express"]
APPS = Path(__file__).parent / "apps"
COUNTER = yaml.safe_load((APPS / "counter.yaml").read_text())["app"]

# A button whose action has no handler fails validation, not parsing.
NO_HANDLER = {**EXAMPLE, "handlers": {}}
NO_HANDLER_ERROR = "action 'add' has no handler"


def unparsable(output: Output) -> str:
    """A reply each route refuses before validation: Express without sections, JSON without handlers."""
    if output == "express":
        return "no sections here"
    return json.dumps({"data": {}, "components": []})


def tool_returns(messages: list[ModelMessage]) -> list[str]:
    return [
        str(part.content)
        for message in messages
        if isinstance(message, ModelRequest)
        for part in message.parts
        if isinstance(part, ToolReturnPart)
    ]


def user_prompts(messages: list[ModelMessage]) -> list[str]:
    return [
        part.content
        for message in messages
        if isinstance(message, ModelRequest)
        for part in message.parts
        if isinstance(part, UserPromptPart) and isinstance(part.content, str)
    ]


async def chat(
    pool: AsyncMonty,
    chat_model: FunctionModel,
    build_model: FunctionModel,
    output: Output = "tool",
    retries: int = 3,
) -> tuple[str, ChatDeps]:
    deps = ChatDeps(pool=pool, builder=builder(build_model, retries, output))
    result = await chat_agent(chat_model).run("I want an app.", deps=deps)
    return result.output, deps


async def test_a_reply_without_a_build_leaves_the_state_alone(
    pool: AsyncMonty, chat_replying: Callable[..., Any], builder_replying: Any
) -> None:
    talk, _ = chat_replying("What should it count?")
    build, built = builder_replying("tool")

    reply, deps = await chat(pool, talk, build)

    assert reply == "What should it count?"
    assert deps.state == {}
    assert built == []


async def test_a_build_puts_the_app_in_the_state(
    pool: AsyncMonty, chat_replying: Any, builder_replying: Any
) -> None:
    talk, said = chat_replying(["A todo list."], "Here is your todo list.")
    build, built = builder_replying("tool", EXAMPLE)

    reply, deps = await chat(pool, talk, build)

    assert reply == "Here is your todo list."
    assert deps.state == {"app": EXAMPLE}
    assert user_prompts(built[0]) == [prompt("A todo list.", [])]
    assert tool_returns(said[1]) == [
        "Built the app. Its actions: add. Its data: draft, items."
    ]


@pytest.mark.parametrize("output", ROUTES)
async def test_a_failed_build_tells_the_chat_the_final_validation_errors(
    pool: AsyncMonty, chat_replying: Any, builder_replying: Any, output: Output
) -> None:
    talk, said = chat_replying(["A todo list."], "It failed.")
    build, _ = builder_replying(output, unparsable(output), NO_HANDLER)

    _, deps = await chat(pool, talk, build, output, retries=1)

    [returned] = tool_returns(said[1])
    assert returned.startswith("The build failed: ")
    assert NO_HANDLER_ERROR in returned
    assert deps.state == {}


@pytest.mark.parametrize("output", ROUTES)
async def test_a_failed_build_tells_the_chat_the_final_parse_errors(
    pool: AsyncMonty, chat_replying: Any, builder_replying: Any, output: Output
) -> None:
    talk, said = chat_replying(["A todo list."], "It failed.")
    build, _ = builder_replying(output, NO_HANDLER, unparsable(output))

    await chat(pool, talk, build, output, retries=1)

    [returned] = tool_returns(said[1])
    assert NO_HANDLER_ERROR not in returned
    assert "Exceeded maximum" not in returned


@pytest.mark.parametrize("output", ROUTES)
async def test_a_build_without_retries_reports_its_parse_error(
    pool: AsyncMonty, chat_replying: Any, builder_replying: Any, output: Output
) -> None:
    talk, said = chat_replying(["A todo list."], "It failed.")
    build, _ = builder_replying(output, unparsable(output))

    await chat(pool, talk, build, output, retries=0)

    [returned] = tool_returns(said[1])
    assert returned.startswith("The build failed: ")
    assert "Exceeded maximum" not in returned


async def test_builds_in_one_response_run_in_order(
    pool: AsyncMonty, chat_replying: Any
) -> None:
    talk, _ = chat_replying(["A counter.", "A todo list."], "Done.")
    started: list[str] = []

    async def respond(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        [request] = user_prompts(messages)
        started.append(request)
        # The first build is the slower one: run together, it would land last.
        if request.startswith("A counter."):
            await asyncio.sleep(0.1)
        app = COUNTER if request.startswith("A counter.") else EXAMPLE
        return ModelResponse(
            parts=[ToolCallPart(info.output_tools[0].name, json.dumps(app))]
        )

    _, deps = await chat(pool, talk, FunctionModel(respond))

    assert started == [prompt("A counter.", []), prompt("A todo list.", [])]
    assert deps.state == {"app": EXAMPLE}


def test_a_rejection_without_a_known_cause_is_the_error_itself() -> None:
    error = UnexpectedModelBehavior("Exceeded maximum output retries (0)")

    assert rejection(error) == "Exceeded maximum output retries (0)"


def test_the_instructions_name_every_component_an_app_can_use() -> None:
    for name in CATALOG.to_json()["components"]:
        assert name in INSTRUCTIONS


def test_the_instructions_state_what_an_app_cannot_do() -> None:
    for limit in ("styles", "JavaScript", "timer", "drag", "network"):
        assert limit in INSTRUCTIONS

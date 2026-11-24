import asyncio
import copy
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
    TextPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_monty import AsyncMonty

from haiku.love.app import CATALOG
from haiku.love.builder import EXAMPLE, builder, edit_description, prompt, rejection
from haiku.love.chat import INSTRUCTIONS, ChatDeps, chat_agent, outline
from haiku.love.express import to_reply

Output = Literal["tool", "native", "express"]
ROUTES: list[Output] = ["tool", "native", "express"]
APPS = Path(__file__).parent / "apps"
COUNTER = yaml.safe_load((APPS / "counter.yaml").read_text())["app"]

# A button whose action has no handler fails validation, not parsing.
NO_HANDLER = {**EXAMPLE, "handlers": {}}
GO = {"event": {"name": "go"}}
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
    state: dict[str, Any] | None = None,
    live: dict[str, Any] | None = None,
) -> tuple[str, ChatDeps]:
    deps = ChatDeps(
        pool=pool,
        builder=builder(build_model, retries, output),
        output=output,
        state=state or {},
    )
    if live is not None:
        deps.live = live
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


async def test_the_first_change_builds_from_the_request_alone(
    pool: AsyncMonty, chat_replying: Any, builder_replying: Any
) -> None:
    talk, said = chat_replying(["A todo list."], "Here is your todo list.")
    build, built = builder_replying("tool", EXAMPLE)

    reply, deps = await chat(pool, talk, build)

    assert reply == "Here is your todo list."
    assert deps.state["app"] == EXAMPLE
    assert user_prompts(built[0]) == [prompt("A todo list.", [])]
    assert tool_returns(said[1]) == ["The app is on screen."]


@pytest.mark.parametrize("output", ROUTES)
def test_a_change_shows_the_builder_the_app_then_the_request(output: Output) -> None:
    current = to_reply(COUNTER) if output == "express" else json.dumps(COUNTER)

    described = edit_description(COUNTER, "Add a reset button.", output)

    assert current in described
    assert described.index(current) < described.index("Add a reset button.")


async def test_a_later_change_hands_the_builder_the_current_app(
    pool: AsyncMonty, chat_replying: Any, builder_replying: Any
) -> None:
    talk, _ = chat_replying(["Make it a todo list."], "Done.")
    build, built = builder_replying("tool", EXAMPLE)

    _, deps = await chat(pool, talk, build, state={"app": COUNTER})

    assert deps.state["app"] == EXAMPLE
    assert user_prompts(built[0]) == [
        prompt(edit_description(COUNTER, "Make it a todo list.", "tool"), [])
    ]


async def test_starting_over_builds_from_the_request_alone(
    pool: AsyncMonty, chat_replying: Any, builder_replying: Any
) -> None:
    talk, _ = chat_replying([("start over", "A todo list.")], "Done.")
    build, built = builder_replying("tool", EXAMPLE)

    _, deps = await chat(pool, talk, build, state={"app": COUNTER})

    assert deps.state["app"] == EXAMPLE
    assert user_prompts(built[0]) == [prompt("A todo list.", [])]


async def test_a_failed_change_keeps_the_app(
    pool: AsyncMonty, chat_replying: Any, builder_replying: Any
) -> None:
    talk, said = chat_replying(["Drop the handlers."], "It failed.")
    build, _ = builder_replying("tool", NO_HANDLER)

    _, deps = await chat(pool, talk, build, retries=0, state={"app": COUNTER})

    [returned] = tool_returns(said[1])
    assert returned.startswith("The change failed: ")
    assert NO_HANDLER_ERROR in returned
    assert deps.state == {"app": COUNTER}


async def test_a_second_change_in_one_response_sees_the_first(
    pool: AsyncMonty, chat_replying: Any, builder_replying: Any
) -> None:
    talk, _ = chat_replying(["A todo list.", "A counter."], "Done.")
    build, built = builder_replying("tool", EXAMPLE, COUNTER)

    _, deps = await chat(pool, talk, build)

    assert user_prompts(built[1]) == [
        prompt(edit_description(EXAMPLE, "A counter.", "tool"), [])
    ]
    assert deps.state["app"] == COUNTER


async def test_the_instructions_name_the_app_on_screen(
    pool: AsyncMonty, builder_replying: Any
) -> None:
    seen: list[str | None] = []

    def respond(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        seen.append(info.instructions)
        if len(seen) == 1:
            return ModelResponse(
                parts=[ToolCallPart("change_app", {"request": "A todo list."})]
            )
        return ModelResponse(parts=[TextPart("Done.")])

    build, _ = builder_replying("tool", EXAMPLE)

    await chat(pool, FunctionModel(respond), build)

    before, after = seen
    assert before is not None and "There is no app yet." in before
    assert after is not None
    assert (
        f"The app on screen:\n{outline(EXAMPLE)}\n"
        'Its data now: {"draft": "", "items": []}.'
    ) in after


async def test_the_instructions_show_the_live_data_and_the_users_presses(
    pool: AsyncMonty, builder_replying: Any
) -> None:
    seen: list[str | None] = []

    def respond(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        seen.append(info.instructions)
        return ModelResponse(parts=[TextPart("I see.")])

    build, _ = builder_replying("tool")
    live = {
        "data": {"draft": "", "items": [{"text": "milk", "done": False}]},
        "presses": [
            {"seq": 4, "action": "add", "context": {"text": "milk"}},
            {"seq": 5, "action": "toggle", "context": {"id": 1}},
        ],
    }

    await chat(pool, FunctionModel(respond), build, state={"app": EXAMPLE}, live=live)

    [instructions] = seen
    assert instructions is not None
    assert (
        'Its data now: {"draft": "", "items": [{"text": "milk", "done": false}]}.\n'
        "Since your last message the user pressed: "
        'add {"text": "milk"}, toggle {"id": 1}.'
    ) in instructions


async def test_a_change_that_leaves_the_app_as_it_was_keeps_its_id_and_data(
    pool: AsyncMonty, chat_replying: Any, builder_replying: Any
) -> None:
    talk, _ = chat_replying(["Keep it."], "Nothing changed.")
    build, _ = builder_replying("tool", COUNTER)
    live = {"data": {"count": 3}, "presses": []}

    _, deps = await chat(
        pool, talk, build, state={"app": COUNTER, "app_id": "same"}, live=live
    )

    assert deps.state == {"app": COUNTER, "app_id": "same"}
    assert deps.live == live


async def test_a_change_gives_the_app_a_new_id_and_starts_its_data_afresh(
    pool: AsyncMonty, chat_replying: Any, builder_replying: Any
) -> None:
    talk, _ = chat_replying(["Add a reset."], "Done.")
    build, _ = builder_replying("tool", EXAMPLE)
    live = {
        "data": {"count": 3},
        "presses": [{"seq": 1, "action": "add", "context": {}}],
    }

    _, deps = await chat(
        pool, talk, build, state={"app": COUNTER, "app_id": "old"}, live=live
    )

    assert isinstance(deps.state["app_id"], str)
    assert deps.state["app_id"] != "old"
    assert deps.live == {"data": None, "presses": []}


ADD_MILK = [{"fill": "/draft", "value": "milk"}, {"press": "add"}]


async def test_trying_the_app_shows_the_data_after_each_step(
    pool: AsyncMonty, chat_replying: Any, builder_replying: Any
) -> None:
    talk, said = chat_replying([("try", ADD_MILK)], "It adds items.")
    build, built = builder_replying("tool")
    app = copy.deepcopy(EXAMPLE)

    _, deps = await chat(pool, talk, build, state={"app": app})

    assert tool_returns(said[1]) == [
        'The app starts with: {"draft": "", "items": []}\n'
        'After step 1: {"draft": "milk", "items": []}\n'
        'After step 2: {"draft": "", "items": [{"text": "milk", "done": false}]}'
    ]
    assert deps.state == {"app": EXAMPLE}
    assert built == []


async def test_trying_the_app_reports_the_step_that_failed(
    pool: AsyncMonty, chat_replying: Any, builder_replying: Any
) -> None:
    raising = {
        **EXAMPLE,
        "handlers": {"add": "def handle(state, event):\n    return 1 / 0\n"},
    }
    talk, said = chat_replying([("try", ADD_MILK)], "It is broken.")
    build, _ = builder_replying("tool")

    _, deps = await chat(pool, talk, build, state={"app": copy.deepcopy(raising)})

    [returned] = tool_returns(said[1])
    *_, failed = returned.splitlines()
    assert failed.startswith("Step 2 failed: handler 'add': ")
    assert "ZeroDivisionError" in failed
    assert deps.state == {"app": raising}


async def test_trying_a_step_that_cannot_be_taken_says_why(
    pool: AsyncMonty, chat_replying: Any, builder_replying: Any
) -> None:
    talk, said = chat_replying([("try", [{"press": "remove"}])], "No.")
    build, _ = builder_replying("tool")

    await chat(pool, talk, build, state={"app": EXAMPLE})

    [returned] = tool_returns(said[1])
    assert returned.splitlines()[-1] == "Step 1 failed: no component sends 'remove'"


async def test_trying_with_no_app_says_so(
    pool: AsyncMonty, chat_replying: Any, builder_replying: Any
) -> None:
    talk, said = chat_replying([("try", ADD_MILK)], "There is nothing yet.")
    build, _ = builder_replying("tool")

    _, deps = await chat(pool, talk, build)

    assert tool_returns(said[1]) == ["There is no app yet."]
    assert deps.state == {}


def test_the_outline_shows_the_tree_with_labels_bindings_and_actions() -> None:
    assert outline(EXAMPLE) == (
        "Column root\n"
        '  TextField draft "New item", bound to /draft\n'
        '  Button add "Add", runs add\n'
        "  List items, one per item of /items\n"
        "    Row item\n"
        '      CheckBox item_done "Done", bound to done\n'
        "      Text item_text, showing text"
    )


def test_the_outline_names_a_modals_trigger_and_content() -> None:
    app = {
        "components": [
            {"id": "root", "component": "Modal", "trigger": "open", "content": "body"},
            {"id": "open", "component": "Button", "child": "icon", "action": GO},
            {"id": "icon", "component": "Icon", "name": "edit"},
            {"id": "body", "component": "Text", "text": {"@call": "now"}},
        ]
    }

    assert outline(app) == (
        "Modal root\n"
        "  trigger: Button open, runs go\n"
        '    Icon icon "edit"\n'
        "  content: Text body, showing a computed value"
    )


def test_the_outline_titles_each_tab() -> None:
    app = {
        "components": [
            {
                "id": "root",
                "component": "Tabs",
                "tabs": [
                    {"title": "One", "child": "one"},
                    {"title": {"@path": "/second"}, "child": "two"},
                ],
            },
            {"id": "one", "component": "Text", "text": "first"},
            {"id": "two", "component": "Divider"},
        ]
    }

    assert outline(app) == (
        'Tabs root\n  tab "One": Text one "first"\n  tab showing /second: Divider two'
    )


@pytest.mark.parametrize("output", ROUTES)
async def test_a_failed_change_tells_the_chat_the_final_validation_errors(
    pool: AsyncMonty, chat_replying: Any, builder_replying: Any, output: Output
) -> None:
    talk, said = chat_replying(["A todo list."], "It failed.")
    build, _ = builder_replying(output, unparsable(output), NO_HANDLER)

    _, deps = await chat(pool, talk, build, output, retries=1)

    [returned] = tool_returns(said[1])
    assert returned.startswith("The change failed: ")
    assert NO_HANDLER_ERROR in returned
    assert deps.state == {}


@pytest.mark.parametrize("output", ROUTES)
async def test_a_failed_change_tells_the_chat_the_final_parse_errors(
    pool: AsyncMonty, chat_replying: Any, builder_replying: Any, output: Output
) -> None:
    talk, said = chat_replying(["A todo list."], "It failed.")
    build, _ = builder_replying(output, NO_HANDLER, unparsable(output))

    await chat(pool, talk, build, output, retries=1)

    [returned] = tool_returns(said[1])
    assert NO_HANDLER_ERROR not in returned
    assert "Exceeded maximum" not in returned


@pytest.mark.parametrize("output", ROUTES)
async def test_a_change_without_retries_reports_its_parse_error(
    pool: AsyncMonty, chat_replying: Any, builder_replying: Any, output: Output
) -> None:
    talk, said = chat_replying(["A todo list."], "It failed.")
    build, _ = builder_replying(output, unparsable(output))

    await chat(pool, talk, build, output, retries=0)

    [returned] = tool_returns(said[1])
    assert returned.startswith("The change failed: ")
    assert "Exceeded maximum" not in returned


async def test_changes_in_one_response_run_in_order(
    pool: AsyncMonty, chat_replying: Any
) -> None:
    talk, _ = chat_replying(["A counter.", "A todo list."], "Done.")
    started: list[str] = []

    async def respond(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        [request] = user_prompts(messages)
        started.append(request)
        # The first change is the slower one: run together, it would land last.
        if request.startswith("A counter."):
            await asyncio.sleep(0.1)
        app = COUNTER if request.startswith("A counter.") else EXAMPLE
        return ModelResponse(
            parts=[ToolCallPart(info.output_tools[0].name, json.dumps(app))]
        )

    _, deps = await chat(pool, talk, FunctionModel(respond))

    assert started == [
        prompt("A counter.", []),
        prompt(edit_description(COUNTER, "A todo list.", "tool"), []),
    ]
    assert deps.state["app"] == EXAMPLE


def test_a_rejection_without_a_known_cause_is_the_error_itself() -> None:
    error = UnexpectedModelBehavior("Exceeded maximum output retries (0)")

    assert rejection(error) == "Exceeded maximum output retries (0)"


def test_the_instructions_name_every_component_an_app_can_use() -> None:
    for name in CATALOG.to_json()["components"]:
        assert name in INSTRUCTIONS


def test_the_instructions_state_what_an_app_cannot_do() -> None:
    for limit in ("styles", "JavaScript", "timer", "drag", "network"):
        assert limit in INSTRUCTIONS

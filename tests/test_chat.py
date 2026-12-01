import asyncio
import json
import time
from collections.abc import AsyncIterable, Callable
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
from pydantic_ai.models.test import TestModel
from pydantic_monty import AsyncMonty

from haiku.love.app import CATALOG
from haiku.love.builder import EXAMPLE, builder, edit_description, prompt, rejection
from haiku.love.chat import (
    CHAT_GRANTS,
    DATA_LIMIT,
    INSTRUCTIONS,
    Answer,
    AppStepsEvent,
    ChatDeps,
    Commands,
    chat_agent,
    outline,
    use_app,
)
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
    assert user_prompts(built[0]) == [prompt("A todo list.", CHAT_GRANTS)]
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
        prompt(edit_description(COUNTER, "Make it a todo list.", "tool"), CHAT_GRANTS)
    ]


async def test_starting_over_builds_from_the_request_alone(
    pool: AsyncMonty, chat_replying: Any, builder_replying: Any
) -> None:
    talk, _ = chat_replying([("start over", "A todo list.")], "Done.")
    build, built = builder_replying("tool", EXAMPLE)

    _, deps = await chat(pool, talk, build, state={"app": COUNTER})

    assert deps.state["app"] == EXAMPLE
    assert user_prompts(built[0]) == [prompt("A todo list.", CHAT_GRANTS)]


async def test_the_first_app_gets_its_files(
    pool: AsyncMonty, chat_replying: Any, builder_replying: Any
) -> None:
    talk, _ = chat_replying(["A counter."], "Done.")
    build, _ = builder_replying("tool", COUNTER)

    _, deps = await chat(pool, talk, build)

    assert isinstance(deps.state["files_id"], str) and deps.state["files_id"]


async def test_an_edit_keeps_the_files_of_the_app_on_screen(
    pool: AsyncMonty, chat_replying: Any, builder_replying: Any
) -> None:
    talk, _ = chat_replying(["Make it a todo list."], "Done.")
    build, _ = builder_replying("tool", EXAMPLE)
    state = {"app": COUNTER, "app_id": "a1", "files_id": "f1"}

    _, deps = await chat(pool, talk, build, state=state)

    assert deps.state["files_id"] == "f1"
    assert deps.state["app_id"] != "a1"


async def test_starting_over_gives_new_ids_even_for_the_same_app(
    pool: AsyncMonty, chat_replying: Any, builder_replying: Any
) -> None:
    talk, _ = chat_replying([("start over", "A counter.")], "Done.")
    build, _ = builder_replying("tool", COUNTER)
    state = {"app": COUNTER, "app_id": "a1", "files_id": "f1"}
    live = {"data": {"count": 3}, "presses": []}

    _, deps = await chat(pool, talk, build, state=state, live=live)

    assert deps.state["app"] == COUNTER
    assert deps.state["app_id"] not in ("a1", "")
    assert deps.state["files_id"] not in ("f1", "")
    assert deps.live == {"data": None, "presses": []}


async def test_the_instructions_list_the_apps_files(
    pool: AsyncMonty, chat_replying: Any, builder_replying: Any
) -> None:
    talk, said = chat_replying("I see.")
    build, _ = builder_replying("tool")
    app = {**EXAMPLE, "grants": {"files": True}}
    long = "x" * 100
    files = {"notes.txt": f"one\ntwo\nthree\nfour\n{long}", "empty.txt": ""}
    asked: list[str] = []

    async def read(files_id: str) -> dict[str, str]:
        asked.append(files_id)
        return files

    deps = ChatDeps(
        pool=pool,
        builder=builder(build),
        state={"app": app, "app_id": "a1", "files_id": "f1"},
        files=read,
    )
    await chat_agent(talk).run("What is in it?", deps=deps)

    [seen] = instructions(said)
    assert seen is not None
    assert (
        "Its files:\n"
        "- notes.txt, 119 bytes, starting:\n"
        "  one\n"
        "  two\n"
        "  three\n"
        "- empty.txt, 0 bytes"
    ) in seen
    assert asked == ["f1"]


async def test_the_instructions_list_starting_files_under_written_ones(
    pool: AsyncMonty, chat_replying: Any, builder_replying: Any
) -> None:
    talk, said = chat_replying("I see.")
    build, _ = builder_replying("tool")
    app = {
        **EXAMPLE,
        "grants": {"files": True},
        "files": {"a.txt": "start", "b.txt": "start"},
    }

    async def read(files_id: str) -> dict[str, str]:
        return {"b.txt": "written"}

    deps = ChatDeps(
        pool=pool,
        builder=builder(build),
        state={"app": app, "app_id": "a1", "files_id": "f1"},
        files=read,
    )
    await chat_agent(talk).run("What is in it?", deps=deps)

    [seen] = instructions(said)
    assert seen is not None
    assert (
        "- a.txt, 5 bytes, starting:\n  start\n- b.txt, 7 bytes, starting:\n  written"
        in seen
    )


async def test_the_instructions_say_when_an_app_with_files_has_none(
    pool: AsyncMonty, chat_replying: Any, builder_replying: Any
) -> None:
    talk, said = chat_replying("I see.")
    build, _ = builder_replying("tool")
    app = {**EXAMPLE, "grants": {"files": True}}

    await chat(pool, talk, build, state={"app": app, "app_id": "a1", "files_id": "f1"})

    [seen] = instructions(said)
    assert seen is not None and "It has no files yet." in seen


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
        prompt(edit_description(EXAMPLE, "A counter.", "tool"), CHAT_GRANTS)
    ]
    assert deps.state["app"] == COUNTER


def instructions(said: list[list[ModelMessage]]) -> list[str | None]:
    return [
        messages[-1].instructions
        for messages in said
        if isinstance(messages[-1], ModelRequest)
    ]


async def test_the_instructions_name_the_app_on_screen(
    pool: AsyncMonty, chat_replying: Any, builder_replying: Any
) -> None:
    talk, said = chat_replying(["A todo list."], "Done.")
    build, _ = builder_replying("tool", EXAMPLE)

    await chat(pool, talk, build)

    before, after = instructions(said)
    assert before is not None and "There is no app yet." in before
    assert after is not None
    assert (
        f"The app on screen:\n{outline(EXAMPLE)}\n"
        'Its data now: {"draft": "", "items": []}.'
    ) in after


async def test_the_instructions_say_what_the_app_on_screen_may_reach(
    pool: AsyncMonty, chat_replying: Any, builder_replying: Any
) -> None:
    talk, said = chat_replying("I see.")
    build, _ = builder_replying("tool")
    grants = {"files": True, "fetch": ["https://a.example"], "complete": True}

    await chat(
        pool,
        talk,
        build,
        state={"app": {**EXAMPLE, "grants": grants}, "files_id": "f1"},
    )

    [seen] = instructions(said)
    assert seen is not None
    assert (
        "It may use its files in /files, fetch from https://a.example, and ask a language model."
    ) in seen


async def test_the_instructions_say_whether_the_app_has_a_start_hook(
    pool: AsyncMonty, chat_replying: Any, builder_replying: Any
) -> None:
    talk, said = chat_replying("I see.", "I see.")
    build, _ = builder_replying("tool")
    hooks = {"start": "def handle(state, event):\n    return state\n"}

    await chat(pool, talk, build, state={"app": {**EXAMPLE, "hooks": hooks}})
    await chat(pool, talk, build, state={"app": EXAMPLE})

    with_hook, without = instructions(said)
    assert with_hook is not None and without is not None
    assert "Its start hook runs each time it starts." in with_hook
    assert "start hook" not in without


async def test_the_instructions_say_nothing_of_grants_for_an_app_without_any(
    pool: AsyncMonty, chat_replying: Any, builder_replying: Any
) -> None:
    talk, said = chat_replying("I see.")
    build, _ = builder_replying("tool")

    await chat(pool, talk, build, state={"app": {**EXAMPLE, "grants": {}}})

    [seen] = instructions(said)
    assert seen is not None and "It may use" not in seen


async def test_the_chat_grants_what_an_app_declares(
    pool: AsyncMonty, chat_replying: Any, builder_replying: Any
) -> None:
    talk, _ = chat_replying(["Show the weather."], "Done.")
    grants = {"fetch": ["https://a.example"], "complete": True, "files": True}
    build, built = builder_replying("tool", {**COUNTER, "grants": grants})

    state = {"app": COUNTER, "app_id": "a1", "files_id": "f1"}

    _, deps = await chat(pool, talk, build, state=state)

    assert deps.state["app"]["grants"] == grants
    assert "any http or https origin" in user_prompts(built[0])[0]


def test_the_instructions_say_to_name_what_an_app_reaches() -> None:
    assert "tell the user which addresses it reaches" in INSTRUCTIONS
    assert "line, bar, area, scatter or pie chart" in INSTRUCTIONS
    assert "With a Map it can show places and take the place the user clicks" in (
        INSTRUCTIONS
    )


async def test_the_instructions_show_the_live_data_and_the_users_presses(
    pool: AsyncMonty, chat_replying: Any, builder_replying: Any
) -> None:
    talk, said = chat_replying("I see.")
    build, _ = builder_replying("tool")
    live = {
        "data": {"draft": "", "items": [{"text": "milk", "done": False}]},
        "presses": [
            {"seq": 4, "action": "add", "context": {"text": "milk"}},
            {"seq": 5, "action": "toggle", "context": {"id": 1}},
        ],
    }

    await chat(pool, talk, build, state={"app": EXAMPLE}, live=live)

    [seen] = instructions(said)
    assert seen is not None
    assert (
        'Its data now: {"draft": "", "items": [{"text": "milk", "done": false}]}.\n'
        "Since your last message the user pressed: "
        'add {"text": "milk"}, toggle {"id": 1}.'
    ) in seen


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


class Browser(Commands):
    """Commands answered by a stand-in for the user's browser, as soon as they wait."""

    def __init__(self, answer: dict[str, Any] | None, after: float = 0.0) -> None:
        super().__init__()
        self.reply = answer
        self.after = after

    def expect(self, session: str, command: str) -> "asyncio.Future[Answer]":
        waiting = super().expect(session, command)
        if self.reply is not None:
            reply = Answer.model_validate(self.reply)
            asyncio.get_running_loop().call_later(
                self.after, self.answer, session, command, reply
            )
        return waiting


async def use(
    pool: AsyncMonty,
    talk: FunctionModel,
    build: FunctionModel,
    browser: Commands,
    state: dict[str, Any] | None = None,
    timeout: float = 5.0,
    grace: float = 0.0,
) -> tuple[ChatDeps, list[AppStepsEvent]]:
    deps = ChatDeps(
        pool=pool,
        builder=builder(build),
        state=state or {},
        session_id="s1",
        commands=browser,
        timeout=timeout,
        grace=grace,
    )
    sent: list[AppStepsEvent] = []

    async def watch(_: Any, events: AsyncIterable[Any]) -> None:
        async for event in events:
            if isinstance(event, AppStepsEvent):
                sent.append(event)

    await chat_agent(talk).run("Add milk.", deps=deps, event_stream_handler=watch)
    return deps, sent


async def test_using_the_app_sends_the_steps_to_the_browser_and_returns_its_answer(
    pool: AsyncMonty, chat_replying: Any, builder_replying: Any
) -> None:
    talk, said = chat_replying([("use", ADD_MILK)], "Added.")
    build, _ = builder_replying("tool")
    milk = {"draft": "", "items": [{"text": "milk", "done": False}]}
    browser = Browser(
        {
            "start": {"draft": "", "items": []},
            "states": [{"draft": "milk", "items": []}, milk],
        }
    )

    deps, sent = await use(pool, talk, build, browser, {"app": EXAMPLE, "app_id": "a1"})

    [event] = sent
    assert (event.app_id, event.steps) == ("a1", ADD_MILK)
    assert 4 < event.deadline - time.time() <= 5
    assert tool_returns(said[1]) == [
        'The app started with: {"draft": "", "items": []}\n'
        'After step 1: {"draft": "milk", "items": []}\n'
        'After step 2: {"draft": "", "items": [{"text": "milk", "done": false}]}'
    ]
    assert deps.live["data"] == milk
    assert not browser.waiting("s1", event.command)


async def test_the_agent_sees_a_large_data_model_cut(
    pool: AsyncMonty, chat_replying: Any, builder_replying: Any
) -> None:
    talk, said = chat_replying([("use", [{"press": "inc"}])], "Drawn.")
    build, _ = builder_replying("tool")
    large = {"image": "x" * DATA_LIMIT}
    whole = json.dumps(large)
    cut = f"{whole[:DATA_LIMIT]}… (cut, {len(whole)} characters in all)"
    browser = Browser({"start": {"count": 0}, "states": [large]})

    deps, _ = await use(pool, talk, build, browser, {"app": COUNTER, "app_id": "a1"})

    assert tool_returns(said[1]) == [
        f'The app started with: {{"count": 0}}\nAfter step 1: {cut}'
    ]
    [after] = instructions(said[1:])
    assert after is not None and f"Its data now: {cut}." in after
    assert deps.live["data"] == large


async def test_using_the_app_reports_the_step_that_failed(
    pool: AsyncMonty, chat_replying: Any, builder_replying: Any
) -> None:
    talk, said = chat_replying([("use", [{"press": "remove"}])], "No.")
    build, _ = builder_replying("tool")
    browser = Browser(
        {"start": {"count": 2}, "states": [], "failure": "no component sends 'remove'"}
    )

    deps, _ = await use(pool, talk, build, browser, {"app": COUNTER, "app_id": "a1"})

    assert tool_returns(said[1]) == [
        'The app started with: {"count": 2}\n'
        "Step 1 failed: no component sends 'remove'"
    ]
    assert deps.live["data"] == {"count": 2}


async def test_using_the_app_while_another_app_is_on_screen_says_so(
    pool: AsyncMonty, chat_replying: Any, builder_replying: Any
) -> None:
    talk, said = chat_replying([("use", ADD_MILK)], "Another app is showing.")
    build, _ = builder_replying("tool")
    browser = Browser({"states": [], "failure": "another app is on screen"})

    deps, _ = await use(pool, talk, build, browser, {"app": EXAMPLE, "app_id": "a1"})

    assert tool_returns(said[1]) == ["Step 1 failed: another app is on screen"]
    assert deps.live["data"] is None


async def test_using_the_app_gives_up_when_the_browser_does_not_answer(
    pool: AsyncMonty, chat_replying: Any, builder_replying: Any
) -> None:
    talk, said = chat_replying([("use", ADD_MILK)], "It did not answer.")
    build, _ = builder_replying("tool")
    browser = Browser(None)

    _, sent = await use(
        pool, talk, build, browser, {"app": EXAMPLE, "app_id": "a1"}, timeout=0.05
    )

    assert tool_returns(said[1]) == ["The app on the user's screen did not answer."]
    [event] = sent
    assert not browser.answer("s1", event.command, Answer(start={}, states=[]))


async def test_an_answer_after_the_deadline_is_taken_within_the_grace(
    pool: AsyncMonty, chat_replying: Any, builder_replying: Any
) -> None:
    talk, said = chat_replying([("use", ADD_MILK)], "Ran out of time.")
    build, _ = builder_replying("tool")
    browser = Browser(
        {
            "start": {"draft": "", "items": []},
            "states": [],
            "failure": "ran out of time",
        },
        after=0.05,
    )

    await use(
        pool,
        talk,
        build,
        browser,
        {"app": EXAMPLE, "app_id": "a1"},
        timeout=0.01,
        grace=5.0,
    )

    assert tool_returns(said[1]) == [
        'The app started with: {"draft": "", "items": []}\n'
        "Step 1 failed: ran out of time"
    ]


def test_use_app_gives_the_browser_two_minutes_and_waits_95_seconds_more(
    pool: AsyncMonty,
) -> None:
    deps = ChatDeps(pool=pool, builder=builder(TestModel()))

    assert (deps.timeout, deps.grace) == (120.0, 95.0)


async def test_using_the_app_with_none_on_screen_says_so(
    pool: AsyncMonty, chat_replying: Any, builder_replying: Any
) -> None:
    talk, said = chat_replying([("use", ADD_MILK)], "There is nothing yet.")
    build, _ = builder_replying("tool")

    _, sent = await use(pool, talk, build, Browser(None))

    assert tool_returns(said[1]) == ["There is no app yet."]
    assert sent == []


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
        prompt("A counter.", CHAT_GRANTS),
        prompt(edit_description(COUNTER, "A todo list.", "tool"), CHAT_GRANTS),
    ]
    assert deps.state["app"] == EXAMPLE


def test_a_rejection_without_a_known_cause_is_the_error_itself() -> None:
    error = UnexpectedModelBehavior("Exceeded maximum output retries (0)")

    assert rejection(error) == "Exceeded maximum output retries (0)"


def test_the_instructions_name_every_component_an_app_can_use() -> None:
    for name in CATALOG.to_json()["components"]:
        assert name in INSTRUCTIONS


def test_the_instructions_state_what_an_app_cannot_do() -> None:
    for limit in ("styles", "JavaScript", "timer", "drag"):
        assert limit in INSTRUCTIONS


def test_the_instructions_state_what_an_app_can_reach() -> None:
    assert (
        "It can fetch text from web addresses, ask a language model, and keep text files"
        in INSTRUCTIONS
    )
    assert "FileUpload" in INSTRUCTIONS
    assert "take a text file from the user and give one back" in INSTRUCTIONS


def test_use_app_can_upload() -> None:
    assert '{"upload": "/file"' in (use_app.__doc__ or "")


def test_use_app_can_pick_on_a_map_and_on_a_marker() -> None:
    assert '{"pick": "/picked", "lat": 37.97, "lng": 23.72}' in (use_app.__doc__ or "")
    assert '{"pick": "/picked", "index": 0}' in (use_app.__doc__ or "")

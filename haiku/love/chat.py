import asyncio
import json
import re
import time
import uuid
from collections.abc import Awaitable, Callable, Iterator
from dataclasses import dataclass, field
from typing import Any, Literal

from ag_ui.core import StateSnapshotEvent
from pydantic import BaseModel
from pydantic_ai import (
    Agent,
    CapabilityEvent,
    CustomEvent,
    RunContext,
    ToolReturn,
    UnexpectedModelBehavior,
)
from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.models import Model
from pydantic_ai.toolsets import FunctionToolset
from pydantic_monty import AsyncMonty

from haiku.love.app import CATALOG, App, Grants, action_names
from haiku.love.builder import ANY_ORIGIN, build, edit_description, rejection
from haiku.love.interaction import Step

COMPONENTS = ", ".join(CATALOG.to_json()["components"])
# What the chat's builder may grant an app: everything an app can declare.
CHAT_GRANTS = Grants(files=True, fetch=[ANY_ORIGIN], complete=True)

INSTRUCTIONS = f"""\
You help the user make a small app that runs in their browser. Know what an app can be before you promise anything:

- Its screen is made only of these components: {COMPONENTS}. Rows, columns, lists, cards, tabs and modals lay it out. There are no colors, fonts, shadows, gradients, animations or other styles beyond what the components offer.
- Its logic is Python that runs when the user presses a button, and changes the app's data. Nothing runs on a timer, a key press, hover or while typing, and there is no drag and drop.
- It has no JavaScript. It can fetch text from web addresses, ask a language model, and keep text files, which stay through every change to the app and go when the user starts over. With FileUpload and FileDownload it can take a text file from the user and give one back. With a Chart it can draw a list in its data as a line, bar, area, scatter or pie chart. With a Map it can show places and take the place the user clicks, on the map or on a marker.

How to work:
- The session has one app. change_app changes it, and the first change makes it.
- When the user's message says what the app must do, call change_app straight away. Ask one short question only when you cannot tell what the app should do.
- When the user asks for something an app cannot do, say so in a sentence and build the nearest thing it can, e.g. up and down buttons to reorder a list.
- With no app yet, change_app's request is the whole app: what it shows, what the user can enter, each button and what it does to the data. With an app on screen, the request is only the change, e.g. "Add a button that sets the count back to 0." Leave styling out.
- When the user wants something that keeps nothing of the app on screen, e.g. a quiz in place of a counter, set start_over and make the request the whole new app.
- After a change, compare the app on screen, outlined below, with what the user asked for. Say in a sentence or two what the app does, and say so when it does not match. Never show its JSON or its code.
- use_app presses buttons and fills inputs in the app on the user's screen, as the user would, and shows the data after each step. The user sees each step, and their data changes. Use it when the user asks you to do something in the app, and after a change to what a button does, before you tell the user it works.
- When an app fetches from the web or asks a language model, tell the user which addresses it reaches, or that it asks a model.
- When change_app fails it says why. Call it once more with a clearer request, or tell the user what went wrong.
"""


@dataclass(kw_only=True)
class AppSteps:
    """Steps for the user's browser to do in the app `app_id`, by `deadline` (seconds since the epoch)."""

    command: str
    app_id: str
    steps: list[dict[str, Any]]
    deadline: float


@dataclass(kw_only=True)
class AppStepsRequested(AppSteps, CapabilityEvent, namespace="app"):
    """use_app's steps, as the capability emits them."""


@dataclass(kw_only=True)
class AppStepsEvent(AppSteps, CustomEvent):
    """use_app's steps, as the frontend receives them."""


class Answer(BaseModel):
    """What the browser did with a command: the data it started from, unless it took no step, the data after each step, and why it stopped early."""

    start: dict[str, Any] | None = None
    states: list[dict[str, Any]]
    failure: str | None = None


class Commands:
    """use_app commands waiting for the user's browser to answer, by session and command."""

    def __init__(self) -> None:
        self._waiting: dict[tuple[str, str], asyncio.Future[Answer]] = {}

    def expect(self, session: str, command: str) -> asyncio.Future[Answer]:
        waiting = asyncio.get_running_loop().create_future()
        self._waiting[(session, command)] = waiting
        return waiting

    def waiting(self, session: str, command: str) -> bool:
        return (session, command) in self._waiting

    def answer(self, session: str, command: str, answer: Answer) -> bool:
        """Hand the answer to the command waiting for it: whether one was."""
        waiting = self._waiting.pop((session, command), None)
        if waiting is None or waiting.done():
            return False
        waiting.set_result(answer)
        return True

    def drop(self, session: str, command: str) -> None:
        self._waiting.pop((session, command), None)


async def no_files(files_id: str) -> dict[str, str]:
    return {}


@dataclass
class ChatDeps:
    """What a chat run uses: the pool, the builder, the session's state, which holds the app, and its live data."""

    pool: AsyncMonty
    builder: Agent[AsyncMonty, App]
    output: Literal["tool", "native", "express"] = "tool"
    state: dict[str, Any] = field(default_factory=dict)
    # The app's data in the user's preview, or None for its initial data, and their presses since their last message.
    live: dict[str, Any] = field(default_factory=lambda: {"data": None, "presses": []})
    session_id: str = ""
    commands: Commands = field(default_factory=Commands)
    # How long the user's browser has for use_app's steps, in seconds.
    timeout: float = 120.0
    # How much longer use_app waits for the answer, while a step in flight finishes.
    grace: float = 95.0
    # The files of a set, by its files_id.
    files: Callable[[str], Awaitable[dict[str, str]]] = no_files


# The most of the app's data, as JSON, the agent is shown at once.
DATA_LIMIT = 4000


def data_text(data: Any) -> str:
    """The app's data as JSON, cut at DATA_LIMIT characters."""
    text = json.dumps(data)
    if len(text) <= DATA_LIMIT:
        return text
    return f"{text[:DATA_LIMIT]}… (cut, {len(text)} characters in all)"


def shown(value: Any) -> str:
    """How the outline shows a value: a string in quotes, a binding as its path."""
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, dict) and isinstance(value.get("@path"), str):
        return value["@path"]
    return "a computed value"


def outline(app: dict[str, Any]) -> str:
    """The app's component tree from "root", one line per component."""
    by_id = {c["id"]: c for c in app["components"]}

    def lines(id: str, depth: int, slot: str) -> Iterator[str]:
        component = by_id[id]
        kind = component["component"]
        spec = CATALOG.component_ref_map[kind]
        order = list(component)
        refs = sorted(
            spec.extract_child_references(component),
            key=lambda ref: order.index(re.split(r"[.\[]", ref[1])[0]),
        )
        label = component.get("text", component.get("label", component.get("name")))
        child = by_id.get(component.get("child", ""), {})
        if kind == "Button" and child.get("component") == "Text":
            label = child["text"]
            refs = []
        line = f"{kind} {id}"
        if isinstance(label, str):
            line += f" {shown(label)}"
        elif label is not None:
            line += f", showing {shown(label)}"
        if isinstance(component.get("value"), dict):
            line += f", bound to {shown(component['value'])}"
        if isinstance(component.get("children"), dict):
            line += f", one per item of {component['children']['path']}"
        line += "".join(f", runs {name}" for name in action_names([component]))
        yield "  " * depth + slot + line
        for ref, path in refs:
            yield from lines(ref, depth + 1, prefix(component, path))

    return "\n".join(lines("root", 0, ""))


def prefix(component: dict[str, Any], path: str) -> str:
    """What a child's line starts with: the Modal slot or the tab it fills."""
    if path in ("trigger", "content"):
        return f"{path}: "
    tab = re.fullmatch(r"tabs\[(\d+)\]\.child", path)
    if tab is None:
        return ""
    title = component["tabs"][int(tab[1])].get("title")
    return (
        f"tab {shown(title)}: "
        if isinstance(title, str)
        else f"tab showing {shown(title)}: "
    )


def reach(grants: Grants) -> str:
    """What an app's grants let it reach, as a sentence, or nothing."""
    parts = (["its files in /files"] if grants.files else []) + (
        [f"fetch from {', '.join(grants.fetch)}"] if grants.fetch else []
    )
    if grants.complete:
        parts.append("ask a language model")
    if not parts:
        return ""
    listed = (
        parts[0] if len(parts) == 1 else f"{', '.join(parts[:-1])}, and {parts[-1]}"
    )
    return f"\nIt may use {listed}."


def listed(files: dict[str, str]) -> str:
    """The app's files for the agent: each name and size, and its first lines."""
    if not files:
        return "\nIt has no files yet."
    lines = ["\nIts files:"]
    for name, text in files.items():
        start = [line[:80] for line in text.splitlines()[:3]]
        size = f"- {name}, {len(text.encode())} bytes"
        lines.append(f"{size}, starting:" if start else size)
        lines += [f"  {line}" for line in start]
    return "\n".join(lines)


async def on_screen(ctx: RunContext[ChatDeps]) -> str:
    app = ctx.deps.state.get("app")
    if app is None:
        return "There is no app yet."
    live = ctx.deps.live
    data = app["data"] if live["data"] is None else live["data"]
    grants = Grants.model_validate(app.get("grants", {}))
    text = f"The app on screen:\n{outline(app)}{reach(grants)}"
    if "start" in app.get("hooks", {}):
        text += "\nIts start hook runs each time it starts."
    if grants.files:
        stored = await ctx.deps.files(ctx.deps.state["files_id"])
        text += listed({**app.get("files", {}), **stored})
    text += f"\nIts data now: {data_text(data)}."
    if live["presses"]:
        pressed = ", ".join(
            f"{p['action']} {json.dumps(p['context'])}" for p in live["presses"]
        )
        text += f"\nSince your last message the user pressed: {pressed}."
    return text


async def change_app(
    ctx: RunContext[ChatDeps], request: str, start_over: bool = False
) -> ToolReturn | str:
    """Make or change the session's app as the request asks, and show it to the user.

    Args:
        request: With no app, the whole app. With one, only the change.
        start_over: Build from the request alone, dropping the app on screen.
    """
    app = ctx.deps.state.get("app")
    description = (
        request
        if app is None or start_over
        else edit_description(app, request, ctx.deps.output)
    )
    try:
        built = await build(ctx.deps.builder, ctx.deps.pool, description, CHAT_GRANTS)
    except UnexpectedModelBehavior as error:
        return f"The change failed: {rejection(error)}"
    # An app keeps only what it sets, so one without grants or files stores none.
    stored = built.model_dump(exclude_defaults=True)
    # A new app gets new files: the preview reopens, and calls for the old ones are refused.
    fresh = app is None or start_over
    if fresh or stored != app:
        ctx.deps.state["app"] = stored
        ctx.deps.state["app_id"] = uuid.uuid4().hex
        ctx.deps.live = {"data": None, "presses": []}
    if fresh:
        ctx.deps.state["files_id"] = uuid.uuid4().hex
    return ToolReturn(
        return_value="The app is on screen.",
        metadata=[StateSnapshotEvent(snapshot=dict(ctx.deps.state))],
    )


async def use_app(ctx: RunContext[ChatDeps], steps: list[Step]) -> str:
    """Do steps in the app on the user's screen, as the user would, and see the data after each. The user sees them, and their data changes.

    Args:
        steps: In order. A fill types a value into the input bound to a data path, e.g. {"fill": "/draft", "value": "milk"}. A press presses the button that sends an action, e.g. {"press": "add"}; "item" picks the n-th such button, from 0, or from the end when negative. An upload stores a text file through the FileUpload bound to a data path and runs its action, e.g. {"upload": "/file", "name": "notes.txt", "content": "..."}. A pick clicks the Map whose value is bound to a data path and runs its action: on the map at a place, e.g. {"pick": "/picked", "lat": 37.97, "lng": 23.72}, or on the marker of the place at an index in its list, e.g. {"pick": "/picked", "index": 0}.
    """
    app = ctx.deps.state.get("app")
    if app is None:
        return "There is no app yet."
    deps = ctx.deps
    command = uuid.uuid4().hex
    answered = deps.commands.expect(deps.session_id, command)
    try:
        await ctx.emit(
            AppStepsRequested(
                command=command,
                app_id=deps.state.get("app_id", ""),
                steps=[step.model_dump(exclude_defaults=True) for step in steps],
                deadline=time.time() + deps.timeout,
            )
        )
        answer = await asyncio.wait_for(answered, deps.timeout + deps.grace)
    except TimeoutError:
        return "The app on the user's screen did not answer."
    finally:
        deps.commands.drop(deps.session_id, command)
    latest = answer.states[-1] if answer.states else answer.start
    if latest is not None:
        deps.live["data"] = latest
    lines = (
        []
        if answer.start is None
        else [f"The app started with: {data_text(answer.start)}"]
    )
    lines += [
        f"After step {number}: {data_text(state)}"
        for number, state in enumerate(answer.states, 1)
    ]
    if answer.failure is not None:
        lines.append(f"Step {len(answer.states) + 1} failed: {answer.failure}")
    return "\n".join(lines)


@dataclass
class AppCapability(AbstractCapability[ChatDeps]):
    """The session's one app: change_app, use_app, and instructions outlining the app on screen."""

    def get_toolset(self) -> FunctionToolset[ChatDeps]:
        # Each change replaces the app, so changes run one at a time, in order.
        return FunctionToolset([change_app, use_app], sequential=True)

    def get_instructions(self) -> Callable[[RunContext[ChatDeps]], Awaitable[str]]:
        return on_screen


def chat_agent(model: Model) -> Agent[ChatDeps, str]:
    """An agent that talks with the user and makes their app with `change_app`."""
    agent = Agent(
        model,
        deps_type=ChatDeps,
        instructions=INSTRUCTIONS,
        capabilities=[AppCapability()],
    )

    # Capability events stay on the server: the steps reach the browser as a custom event.
    @agent.on_event(AppStepsRequested)
    async def forward(ctx: RunContext[ChatDeps], event: AppStepsRequested) -> None:
        await ctx.emit(
            AppStepsEvent(
                command=event.command,
                app_id=event.app_id,
                steps=event.steps,
                deadline=event.deadline,
            )
        )

    return agent

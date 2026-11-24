import json
import re
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from typing import Any, Literal

from ag_ui.core import StateSnapshotEvent
from pydantic_ai import Agent, RunContext, ToolReturn, UnexpectedModelBehavior
from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.models import Model
from pydantic_ai.toolsets import FunctionToolset
from pydantic_monty import AsyncMonty

from haiku.love.app import CATALOG, App, action_names
from haiku.love.builder import build, edit_description, rejection
from haiku.love.host import Fixture, Host
from haiku.love.interaction import Step, play
from haiku.love.runtime import HandlerFailed

COMPONENTS = ", ".join(CATALOG.to_json()["components"])

INSTRUCTIONS = f"""\
You help the user make a small app that runs in their browser. Know what an app can be before you promise anything:

- Its screen is made only of these components: {COMPONENTS}. Rows, columns, lists, cards, tabs and modals lay it out. There are no colors, fonts, shadows, gradients, animations or other styles beyond what the components offer.
- Its logic is Python that runs when the user presses a button, and changes the app's data. Nothing runs on a timer, a key press, hover or while typing, and there is no drag and drop.
- It has no JavaScript, and cannot reach the network, files or a language model.

How to work:
- The session has one app. change_app changes it, and the first change makes it.
- When the user's message says what the app must do, call change_app straight away. Ask one short question only when you cannot tell what the app should do.
- When the user asks for something an app cannot do, say so in a sentence and build the nearest thing it can, e.g. up and down buttons to reorder a list.
- With no app yet, change_app's request is the whole app: what it shows, what the user can enter, each button and what it does to the data. With an app on screen, the request is only the change, e.g. "Add a button that sets the count back to 0." Leave styling out.
- When the user wants something that keeps nothing of the app on screen, e.g. a quiz in place of a counter, set start_over and make the request the whole new app.
- After a change, compare the app on screen, outlined below, with what the user asked for. Say in a sentence or two what the app does, and say so when it does not match. Never show its JSON or its code.
- try_app presses the app's buttons and fills its inputs, from its initial data, and shows the data after each step. Use it after a change to what a button does, before you tell the user it works.
- When change_app fails it says why. Call it once more with a clearer request, or tell the user what went wrong.
"""


@dataclass
class ChatDeps:
    """What a chat run uses: the pool, the builder, the session's state, which holds the app, and its live data."""

    pool: AsyncMonty
    builder: Agent[AsyncMonty, App]
    output: Literal["tool", "native", "express"] = "tool"
    state: dict[str, Any] = field(default_factory=dict)
    # The app's data in the user's preview, or None for its initial data, and their presses since their last message.
    live: dict[str, Any] = field(default_factory=lambda: {"data": None, "presses": []})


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


def on_screen(ctx: RunContext[ChatDeps]) -> str:
    app = ctx.deps.state.get("app")
    if app is None:
        return "There is no app yet."
    live = ctx.deps.live
    data = app["data"] if live["data"] is None else live["data"]
    text = f"The app on screen:\n{outline(app)}\nIts data now: {json.dumps(data)}."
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
        built = await build(ctx.deps.builder, ctx.deps.pool, description, [])
    except UnexpectedModelBehavior as error:
        return f"The change failed: {rejection(error)}"
    if built.model_dump() != app:
        ctx.deps.state["app"] = built.model_dump()
        ctx.deps.state["app_id"] = uuid.uuid4().hex
        ctx.deps.live = {"data": None, "presses": []}
    return ToolReturn(
        return_value="The app is on screen.",
        metadata=[StateSnapshotEvent(snapshot=dict(ctx.deps.state))],
    )


async def try_app(ctx: RunContext[ChatDeps], steps: list[Step]) -> str:
    """Play steps through the app on screen, from its initial data, and see the data after each.

    Args:
        steps: In order. A fill types a value into the input bound to a data path, e.g. {"fill": "/draft", "value": "milk"}. A press presses the button that sends an action, e.g. {"press": "add"}.
    """
    app = ctx.deps.state.get("app")
    if app is None:
        return "There is no app yet."
    played = await play(
        ctx.deps.pool, App.model_validate(app), steps, Host(Fixture(), [])
    )
    lines = [f"The app starts with: {json.dumps(app['data'])}"]
    lines += [
        f"After step {number}: {json.dumps(state)}"
        for number, state in enumerate(played.states, 1)
    ]
    failure = played.failure
    if failure is not None:
        why = failure.message
        if isinstance(failure, HandlerFailed):
            why = f"handler '{failure.handler}': {why}"
        lines.append(f"Step {len(played.states) + 1} failed: {why}")
    return "\n".join(lines)


@dataclass
class AppCapability(AbstractCapability[ChatDeps]):
    """The session's one app: change_app, try_app, and instructions outlining the app on screen."""

    def get_toolset(self) -> FunctionToolset[ChatDeps]:
        # Each change replaces the app, so changes run one at a time, in order.
        return FunctionToolset([change_app, try_app], sequential=True)

    def get_instructions(self) -> Callable[[RunContext[ChatDeps]], str]:
        return on_screen


def chat_agent(model: Model) -> Agent[ChatDeps, str]:
    """An agent that talks with the user and makes their app with `change_app`."""
    return Agent(
        model,
        deps_type=ChatDeps,
        instructions=INSTRUCTIONS,
        capabilities=[AppCapability()],
    )

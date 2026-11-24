from collections.abc import Callable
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
- After a change, say in a sentence or two what the app does. Never show its JSON or its code.
- When change_app fails it says why. Call it once more with a clearer request, or tell the user what went wrong.
"""


@dataclass
class ChatDeps:
    """What a chat run uses: the pool, the builder, and the session's state, which holds the app."""

    pool: AsyncMonty
    builder: Agent[AsyncMonty, App]
    output: Literal["tool", "native", "express"] = "tool"
    state: dict[str, Any] = field(default_factory=dict)


def summary(app: dict[str, Any]) -> str:
    actions = ", ".join(dict.fromkeys(action_names(app["components"]))) or "none"
    data = ", ".join(app["data"]) or "none"
    return f"Its actions: {actions}. Its data: {data}."


def on_screen(ctx: RunContext[ChatDeps]) -> str:
    app = ctx.deps.state.get("app")
    return (
        "There is no app yet." if app is None else f"The app on screen. {summary(app)}"
    )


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
    ctx.deps.state["app"] = built.model_dump()
    return ToolReturn(
        return_value=f"The app is on screen. {summary(ctx.deps.state['app'])}",
        metadata=[StateSnapshotEvent(snapshot=dict(ctx.deps.state))],
    )


@dataclass
class AppCapability(AbstractCapability[ChatDeps]):
    """The session's one app: change_app, and instructions naming the app on screen."""

    def get_toolset(self) -> FunctionToolset[ChatDeps]:
        # Each change replaces the app, so changes run one at a time, in order.
        return FunctionToolset([change_app], sequential=True)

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

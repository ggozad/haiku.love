from dataclasses import dataclass, field
from typing import Any

from ag_ui.core import StateSnapshotEvent
from pydantic_ai import Agent, RunContext, ToolReturn, UnexpectedModelBehavior
from pydantic_ai.models import Model
from pydantic_monty import AsyncMonty

from haiku.love.app import App, action_names
from haiku.love.builder import build, rejection

INSTRUCTIONS = """\
You help the user make a small app: an interface, its data and its logic, running in their browser. The apps cannot reach the network, files or a language model.

- When the user's message says what the app must do, call build_app straight away. Ask one short question only when you cannot tell what the app should do.
- build_app's description is the whole app: what it shows, what the user can enter, each button and what it does to the data. A build replaces the app on screen, so the description holds everything the app should still do.
- After a build, say in a sentence or two what the app does. Never show its JSON or its code.
- When build_app fails it says why. Call it once more with a clearer description, or tell the user what went wrong.
"""


@dataclass
class ChatDeps:
    """What a chat run uses: the pool, the builder, and the session's state, which holds the app."""

    pool: AsyncMonty
    builder: Agent[AsyncMonty, App]
    state: dict[str, Any] = field(default_factory=dict)


def summary(app: App) -> str:
    actions = ", ".join(dict.fromkeys(action_names(app.components))) or "none"
    data = ", ".join(app.data) or "none"
    return f"Built the app. Its actions: {actions}. Its data: {data}."


def chat_agent(model: Model) -> Agent[ChatDeps, str]:
    """An agent that talks with the user and builds their app with `build_app`."""
    agent = Agent(model, deps_type=ChatDeps, instructions=INSTRUCTIONS)

    # Each build replaces the app, so builds run one at a time, in order.
    @agent.tool(sequential=True)
    async def build_app(
        ctx: RunContext[ChatDeps], description: str
    ) -> ToolReturn | str:
        """Build the app the description asks for, and show it to the user in place of any app on screen."""
        try:
            app = await build(ctx.deps.builder, ctx.deps.pool, description, [])
        except UnexpectedModelBehavior as error:
            return f"The build failed: {rejection(error)}"
        ctx.deps.state["app"] = app.model_dump()
        return ToolReturn(
            return_value=summary(app),
            metadata=[StateSnapshotEvent(snapshot=dict(ctx.deps.state))],
        )

    return agent

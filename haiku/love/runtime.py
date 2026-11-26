import json
from typing import Any, Literal

from pydantic import BaseModel
from pydantic_monty import AsyncMonty, MontyError

from haiku.love.app import LIMITS, App, describe
from haiku.love.host import Host


class HandlerFailed(BaseModel):
    handler: str
    kind: Literal["missing", "raised", "state"]
    message: str


async def act(
    pool: AsyncMonty,
    app: App,
    state: dict[str, Any],
    name: str,
    context: dict[str, Any],
    host: Host,
) -> dict[str, Any] | HandlerFailed:
    """Run the handler for `name` and return the new state, or why it failed."""
    if name not in app.handlers:
        return HandlerFailed(
            handler=name, kind="missing", message=f"no handler named '{name}'"
        )
    return await run(pool, app.handlers[name], name, state, context, host)


async def start(
    pool: AsyncMonty, app: App, host: Host
) -> dict[str, Any] | HandlerFailed:
    """The state the app starts with: its `start` hook run on the initial data, or the initial data."""
    if "start" not in app.hooks:
        return app.data
    return await run(pool, app.hooks["start"], "hooks.start", app.data, {}, host)


async def run(
    pool: AsyncMonty,
    source: str,
    name: str,
    state: dict[str, Any],
    context: dict[str, Any],
    host: Host,
) -> dict[str, Any] | HandlerFailed:
    try:
        async with pool.checkout(limits=LIMITS) as session:
            await session.feed_run(source)
            new = await session.feed_run(
                "handle(state, event)",
                inputs={"state": state, "event": context},
                external_lookup=host.functions(),
                os=host.os,
            )
    except MontyError as error:
        return HandlerFailed(handler=name, kind="raised", message=describe(error))
    if not is_json_object(new):
        return HandlerFailed(
            handler=name,
            kind="state",
            message=f"the new state is not a JSON object: {new!r}",
        )
    return new


def is_json_object(value: Any) -> bool:
    if not isinstance(value, dict):
        return False
    try:
        return json.loads(json.dumps(value, allow_nan=False)) == value
    except (TypeError, ValueError):
        return False

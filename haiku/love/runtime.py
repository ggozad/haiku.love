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
    try:
        async with pool.checkout(limits=LIMITS) as session:
            await session.feed_run(app.handlers[name])
            new = await session.feed_run(
                "handle(state, event)",
                inputs={"state": state, "event": context},
                external_lookup=host.functions(),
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

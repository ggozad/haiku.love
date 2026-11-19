from collections.abc import Iterator
from typing import Any

from a2ui.core.basic_catalog import BasicCatalog
from a2ui.core.processing.message_processor import (
    MessageProcessor,
    MessageProcessorOptions,
)
from a2ui.core.validation.payload_validator import STRICT_VALIDATION
from pydantic import BaseModel, ConfigDict
from pydantic_monty import AsyncMonty, MontyError, ResourceLimits

PROTOCOL_VERSION = "1.0"
CATALOG = BasicCatalog(PROTOCOL_VERSION)
CATALOG_ID = "https://a2ui.org/specification/v1_0/catalogs/basic/catalog.json"
SURFACE_ID = "app"
LIMITS = ResourceLimits(max_feed_duration_secs=2.0, max_memory=64 * 1024 * 1024)


class App(BaseModel):
    """An app: its initial data model, one A2UI surface, and a Monty handler per action."""

    model_config = ConfigDict(extra="forbid")

    data: dict[str, Any]
    components: list[dict[str, Any]]
    handlers: dict[str, str]


def message(kind: str, **body: Any) -> dict[str, Any]:
    return {"version": PROTOCOL_VERSION, kind: {"surfaceId": SURFACE_ID, **body}}


def operations(app: App) -> list[dict[str, Any]]:
    """The A2UI messages that create the app's surface with its data model."""
    return [
        message("createSurface", catalogId=CATALOG_ID),
        message("updateComponents", components=app.components),
        message("updateDataModel", path="/", value=app.data),
    ]


def processor() -> MessageProcessor:
    return MessageProcessor(
        catalogs=[CATALOG],
        options=MessageProcessorOptions(validation_config=STRICT_VALIDATION),
    )


def action_names(components: list[dict[str, Any]]) -> Iterator[str]:
    for component in components:
        action = component.get("action")
        event = action.get("event") if isinstance(action, dict) else None
        if isinstance(event, dict) and isinstance(event.get("name"), str):
            yield event["name"]


async def validation_errors(pool: AsyncMonty, app: App) -> list[str]:
    """Why the app cannot run: A2UI errors, actions with no handler, handlers that do not load."""
    errors = [
        f"A2UI: {error['error']['message']}"
        for error in processor().process_messages_with_errors(operations(app))
    ]
    errors += [
        f"action '{name}' has no handler"
        for name in dict.fromkeys(action_names(app.components))
        if name not in app.handlers
    ]
    for name, source in app.handlers.items():
        try:
            async with pool.checkout(limits=LIMITS) as session:
                await session.feed_run(source)
                await session.feed_run("handle")
        except MontyError as error:
            errors.append(f"handler '{name}': {describe(error)}")
    return errors


def describe(error: MontyError) -> str:
    display = getattr(error, "display", None)
    return display(format="type-msg") if display else str(error)

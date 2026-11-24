import re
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


def placement_errors(components: list[dict[str, Any]]) -> list[str]:
    """Components referenced by more than one parent, which the renderer draws in each."""
    places: dict[str, list[str]] = {}
    for component in components:
        spec = CATALOG.component_ref_map.get(component.get("component"))
        for ref, path in spec.extract_child_references(component) if spec else ():
            places.setdefault(ref, []).append(f"{component.get('id')}.{path}")
    errors = []
    for ref, paths in places.items():
        if len(paths) > 1:
            error = f"component '{ref}' is placed more than once, by {' and '.join(paths)}: a component goes in one place."
            if any(path.endswith(".trigger") for path in paths):
                error += " A Modal shows its trigger where the Modal is placed."
            errors.append(error)
    return errors


async def validation_errors(pool: AsyncMonty, app: App) -> list[str]:
    """Why the app cannot run: A2UI errors, components placed more than once, actions with no handler, handlers that do not load."""
    by_id = {c["id"]: c for c in app.components if isinstance(c.get("id"), str)}
    errors = [
        f"A2UI: {line}"
        for error in processor().process_messages_with_errors(operations(app))
        for line in readable(error["error"], by_id)
    ]
    if not errors:
        errors = placement_errors(app.components)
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


# Each failing component's lines start with its type, the first also with "Validation failed for component".
COMPONENT_PREFIX = re.compile(
    r"^(Validation failed for component )?'[^']*': (?=components\.)"
)
COMPONENT_ID = re.compile(r"^components\.([^.:\s]+)")
DIAGNOSTIC = re.compile(
    r"^components\.(?P<id>[^.:\s]+)\.?(?P<path>[^:]*): (?P<problem>.*)$"
)
VALIDATOR = re.compile(r"(function-(after|before|wrap|plain)|list)\[")
BRANCHES = {"ActionEventWrapper": "event", "ActionFunctionCallWrapper": "functionCall"}


def readable(error: dict[str, Any], components: dict[str, dict[str, Any]]) -> list[str]:
    """One line per problem, without pydantic's validator names.

    Lines about the union alternative an action does not take are dropped,
    unless that would drop them all. Anything not shaped as a component
    diagnostic passes through unchanged.
    """
    message = error["message"]
    if error.get("code") != "VALIDATION_FAILED":
        return [message]
    lines: list[str] = []
    dropped: list[str] = []
    for raw in message.splitlines():
        stripped = COMPONENT_PREFIX.sub("", raw)
        named = COMPONENT_ID.match(stripped)
        component = components.get(named[1], {}) if named else {}
        line, branches = without_validators(stripped, keys_of(component))
        found = DIAGNOSTIC.match(line)
        if found is None:
            lines.append(raw)
            continue
        action = component.get("action")
        taken = {"event", "functionCall"} & (
            action.keys() if isinstance(action, dict) else set()
        )
        path = f" {found['path']}" if found["path"] else ""
        rewritten = f"component '{found['id']}'{path}: {found['problem']}"
        if len(taken) == 1 and branches and not branches & taken:
            dropped.append(rewritten)
        else:
            lines.append(rewritten)
    return lines or dropped


def keys_of(value: Any) -> set[str]:
    """Every key in a JSON value, at any depth."""
    if isinstance(value, dict):
        return set(value) | {k for v in value.values() for k in keys_of(v)}
    if isinstance(value, list):
        return {k for v in value for k in keys_of(v)}
    return set()


def without_validators(text: str, keys: set[str]) -> tuple[str, set[str]]:
    """The text with pydantic's `name[...]` validator segments removed, and the union branches they named.

    A segment that is one of the component's own `keys` is a property, and stays.
    """
    kept: list[str] = []
    branches: set[str] = set()
    i = 0
    while i < len(text):
        found = VALIDATOR.match(text, i)
        if found is None or (i > 0 and text[i - 1] not in ".'"):
            kept.append(text[i])
            i += 1
            continue
        depth, j = 0, found.end() - 1
        while j < len(text):
            depth += {"[": 1, "]": -1}.get(text[j], 0)
            if depth == 0:
                break
            j += 1
        else:
            kept.append(text[i:])
            break
        if text[i : j + 1] in keys:
            kept.append(text[i : j + 1])
            i = j + 1
            continue
        inner = text[found.end() : j]
        branches |= {branch for name, branch in BRANCHES.items() if name in inner}
        i = j + 1
    cleaned = re.sub(r"\.{2,}", ".", "".join(kept))
    cleaned = cleaned.replace(".:", ":").replace(".'", "'").replace("'.", "'")
    return cleaned, branches


def describe(error: MontyError) -> str:
    display = getattr(error, "display", None)
    return display(format="type-msg") if display else str(error)

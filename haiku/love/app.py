import ast
import ipaddress
import math
import re
from collections.abc import Iterator
from decimal import ROUND_HALF_UP, Decimal
from typing import Annotated, Any, Literal, NamedTuple
from urllib.parse import urlsplit

from a2ui.core.basic_catalog import BasicCatalog
from a2ui.core.catalog.components import ModelComponentApi
from a2ui.core.processing.message_processor import (
    MessageProcessor,
    MessageProcessorOptions,
)
from a2ui.core.schema.v1_0.common_types import (
    Action,
    ComponentCommon,
    DynamicString,
    DynamicValue,
)
from a2ui.core.validation.payload_validator import STRICT_VALIDATION
from pydantic import BaseModel, ConfigDict, Field, StrictStr, WithJsonSchema
from pydantic_monty import AsyncMonty, MontyError, ResourceLimits

PROTOCOL_VERSION = "1.0"


class FileUploadComponent(ComponentCommon):
    component: Literal["FileUpload"] = "FileUpload"
    model_config = ConfigDict(extra="forbid")
    label: DynamicString = Field(..., description="The text on the upload button.")
    value: DynamicString = Field(
        ...,
        description="The binding of the path the uploaded file's name is written to.",
    )
    action: Action = Field(
        ...,
        description="The action sent once the user's text file is stored under its name, which replaces a file of that name.",
    )


class FileDownloadComponent(ComponentCommon):
    component: Literal["FileDownload"] = "FileDownload"
    model_config = ConfigDict(extra="forbid")
    label: DynamicString = Field(..., description="The text on the download button.")
    file: DynamicString = Field(
        ..., description="The name of the app's file the user saves."
    )


class ChartComponent(ComponentCommon):
    component: Literal["Chart"] = "Chart"
    model_config = ConfigDict(extra="forbid")
    kind: Literal["line", "bar", "area", "scatter", "pie"] = Field(
        ..., description="How the points are drawn."
    )
    data: DynamicValue = Field(
        ...,
        description="The binding of the path of a list of objects, one per point. A handler that appends to the list adds a point.",
    )
    x: StrictStr = Field(
        ..., description="The key of each point's x value, or a pie slice's label."
    )
    y: list[StrictStr] = Field(
        ...,
        min_length=1,
        description="The keys of the values drawn, one series each. A pie takes one, its slices' values.",
    )


class MapComponent(ComponentCommon):
    component: Literal["Map"] = "Map"
    model_config = ConfigDict(extra="forbid")
    data: DynamicValue = Field(
        ...,
        description="The binding of the path of a list of places, objects with lat and lng and an optional label, one marker each. A handler that appends to the list adds a marker.",
    )
    value: DynamicValue | None = Field(
        None,
        description="The binding of the path a click writes: {lat, lng} for a click on the map, and {lat, lng, index} for a click on a marker, index its place's position in the list. Given with action.",
    )
    action: Action | None = Field(
        None,
        description="The action sent after a click writes value. Given with value.",
    )


BASIC = BasicCatalog(PROTOCOL_VERSION)


def catalog_guidelines(instructions: str) -> str:
    """The catalog's own instructions without their examples, which use A2UI's message format."""
    return instructions.split("## Examples")[0].rstrip()


# The basic catalog with the file components, for an app granted files, the Chart and the Map.
CATALOG = BASIC.derive(
    catalog_id="https://haiku.love/catalogs/app/v1/catalog.json",
    components=[
        *BASIC.components.values(),
        ModelComponentApi(FileUploadComponent),
        ModelComponentApi(FileDownloadComponent),
        ModelComponentApi(ChartComponent),
        ModelComponentApi(MapComponent),
    ],
    instructions=catalog_guidelines(BASIC.instructions or ""),
)
CATALOG_ID = CATALOG.catalog_id
FILE_COMPONENTS = ("FileUpload", "FileDownload")
SURFACE_ID = "app"
LIMITS = ResourceLimits(max_feed_duration_secs=2.0, max_memory=64 * 1024 * 1024)
# A lower-case DNS name, an IPv4 address or a bracketed IPv6 one, as browsers write them.
ORIGIN = re.compile(
    r"https?://(?P<host>[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)*|\[[0-9a-f:]+\])(:[1-9][0-9]{0,4})?"
)
NUMERIC_LABEL = re.compile(r"[0-9]+|0x[0-9a-f]*")
FILE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}")
NOT_IN_A_NAME = re.compile(r"[^A-Za-z0-9._-]")
NOT_A_START = re.compile(r"^[^A-Za-z0-9]+")
# ASCII only: Python's \d and \s match more than JavaScript's.
COORDINATE = re.compile(r" *[+-]?([0-9]+(\.[0-9]*)?|\.[0-9]+)([eE][+-]?[0-9]+)? *")
MAX_FILE_BYTES = 64 * 1024


class Grants(BaseModel):
    """What an app may use: its files in /files, fetch from these origins, complete."""

    model_config = ConfigDict(extra="forbid", strict=True)

    files: bool = False
    fetch: list[str] = []
    complete: bool = False


class App(BaseModel):
    """An app: its initial data model, one A2UI surface, a Monty handler per action, its grants, starting files and hooks.

    The `start` hook is a handler run on the initial data when the app starts.
    """

    model_config = ConfigDict(extra="forbid")

    data: dict[str, Any]
    components: list[dict[str, Any]]
    handlers: dict[str, str]
    # Every field's schema names its type: vLLM's Qwen3 tool-call parser passes an argument without one as a string.
    grants: Annotated[Grants, WithJsonSchema(Grants.model_json_schema())] = Grants()
    files: dict[str, str] = {}
    hooks: dict[Literal["start"], StrictStr] = {}


def origin(url: str) -> str | None:
    """A URL's origin, scheme://host[:port] without a default port, or None when it has no http or https one."""
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return None
    host = parts.hostname
    if (
        parts.scheme not in ("http", "https")
        or not host
        or not host.isascii()
        or parts.username is not None
    ):
        return None
    if ":" in host:
        host = f"[{host}]"
    default = {"http": 80, "https": 443}[parts.scheme]
    return f"{parts.scheme}://{host}" + ("" if port in (None, default) else f":{port}")


def is_origin(text: str) -> bool:
    """Whether the text is an origin written as a browser writes it, scheme://host[:port]."""
    written = ORIGIN.fullmatch(text)
    if written is None or origin(text) != text:
        return False
    host = written["host"]
    try:
        if host.startswith("["):
            return ipaddress.IPv6Address(host[1:-1]).compressed == host[1:-1]
        # A browser reads a host whose last label is a number as an IPv4 address.
        if NUMERIC_LABEL.fullmatch(host.rsplit(".", 1)[-1]):
            return str(ipaddress.IPv4Address(host)) == host
    except ValueError:
        return False
    return True


def file_name(uploaded: str) -> str:
    """The plain file name an uploaded file is stored under: other characters `_`, leading ones that are not letters or digits dropped, at most 100."""
    name = NOT_A_START.sub("", NOT_IN_A_NAME.sub("_", uploaded))[:100]
    return name or "file"


def beyond(grants: Grants, allowed: Grants) -> list[str]:
    """What `grants` ask for that `allowed` does not give."""
    extra = [
        name
        for name in ("files", "complete")
        if getattr(grants, name) and not getattr(allowed, name)
    ]
    return extra + [f"fetch from {o}" for o in grants.fetch if o not in allowed.fetch]


def is_binding(value: Any) -> bool:
    return isinstance(value, dict) and isinstance(value.get("@path"), str)


def grant_errors(app: App) -> list[str]:
    """Origins that are not origins, file names that are not plain, files over the size limit, file components without the files grant, charts whose data is not a binding or whose pie has several y keys, and maps whose data, value or action is not as the Map takes them."""
    errors = [
        f"grants: '{url}' is not an origin, scheme://host[:port] with http or https and nothing after"
        for url in app.grants.fetch
        if not is_origin(url)
    ]
    for name, text in app.files.items():
        if not FILE_NAME.fullmatch(name):
            errors.append(
                f"file '{name}': a file name is letters, digits, '.', '_' and '-', starting with a letter or digit, at most 100 characters"
            )
        elif len(text.encode()) > MAX_FILE_BYTES:
            errors.append(f"file '{name}' is over {MAX_FILE_BYTES} bytes")
    errors += [
        f"component '{c['id']}': a FileUpload's value binds the path its file's name is written to"
        for c in app.components
        if c.get("component") == "FileUpload" and not is_binding(c.get("value"))
    ]
    errors += [
        f"component '{c['id']}': a FileUpload's action sends an event to a handler"
        for c in app.components
        if c.get("component") == "FileUpload" and not list(action_names([c]))
    ]
    errors += [
        f"component '{c['id']}': a Chart's data binds the path of its list of points"
        for c in app.components
        if c.get("component") == "Chart" and not is_binding(c.get("data"))
    ]
    errors += [
        f"component '{c['id']}': a pie Chart takes one y key"
        for c in app.components
        if c.get("component") == "Chart"
        and c.get("kind") == "pie"
        and isinstance(c.get("y"), list)
        and len(c["y"]) > 1
    ]
    for c in app.components:
        if c.get("component") == "Map":
            errors += map_errors(c)
    if not app.grants.files:
        errors += [
            f"component '{c['id']}': a {c['component']} needs the files grant"
            for c in app.components
            if c.get("component") in FILE_COMPONENTS
        ]
    return errors


def map_errors(component: dict[str, Any]) -> list[str]:
    errors = []
    if not is_binding(component.get("data")):
        errors.append("a Map's data binds the path of its list of places")
    if ("value" in component) != ("action" in component):
        errors.append("a Map's value and action come together")
    elif "value" in component:
        if not is_binding(component["value"]):
            errors.append("a Map's value binds the path its place is written to")
        if not list(action_names([component])):
            errors.append("a Map's action sends an event to a handler")
    return [f"component '{component['id']}': {error}" for error in errors]


class Marker(NamedTuple):
    index: int
    lat: float
    lng: float


def coordinate(value: Any) -> float | None:
    """A finite number, or a string of a plain decimal as that number, else None."""
    if isinstance(value, bool):
        return None
    if isinstance(value, str) and COORDINATE.fullmatch(value):
        value = float(value)
    if not isinstance(value, int | float):
        return None
    try:
        return value if math.isfinite(value) else None
    except OverflowError:
        return None


def markers(places: Any) -> list[Marker]:
    """The items of a Map's list with coordinates in range, each with its index in the list."""
    found = []
    for index, place in enumerate(places if isinstance(places, list) else []):
        if not isinstance(place, dict):
            continue
        lat, lng = coordinate(place.get("lat")), coordinate(place.get("lng"))
        if lat is not None and lng is not None and -90 <= lat <= 90:
            if -180 <= lng <= 180:
                found.append(Marker(index, lat, lng))
    return found


def clicked(lat: float, lng: float) -> tuple[float, float]:
    """A click's coordinates as written: 6 decimals, a tie away from zero, -0 as 0."""

    def rounded(value: float) -> float:
        return float(Decimal(value).quantize(Decimal("1e-6"), ROUND_HALF_UP)) + 0.0

    return rounded(lat), rounded(lng)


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
    """Why the app cannot run: A2UI errors, components placed more than once, actions with no handler, handlers and hooks that do not load or import what Monty lacks, grants and files."""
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
    sources = [("handler", name, source) for name, source in app.handlers.items()]
    sources += [("hook", name, source) for name, source in app.hooks.items()]
    for kind, name, source in sources:
        try:
            async with pool.checkout(limits=LIMITS) as session:
                await session.feed_run(source)
                await session.feed_run("handle")
                # An import inside handle() runs only when it is called.
                for node in ast.walk(ast.parse(source)):
                    if isinstance(node, ast.Import | ast.ImportFrom):
                        await session.feed_run(ast.unparse(node))
        except MontyError as error:
            errors.append(f"{kind} '{name}': {describe(error)}")
    return errors + grant_errors(app)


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

import json
import re
from typing import Any, Literal

from a2ui.core.schema.v1_0.agent_to_renderer import AgentToRendererMessage
from a2ui.inference_formats.express import ExpressCompiler, ExpressCompilerError
from a2ui.inference_formats.express.prompt_generator import ExpressPromptGenerator
from pydantic import TypeAdapter, ValidationError
from pydantic_ai import ModelRetry

from haiku.love.app import (
    CATALOG,
    CATALOG_ID,
    PROTOCOL_VERSION,
    SURFACE_ID,
    App,
    Grants,
)

# A tag counts only on a line of its own, so the same text inside a value does not end a section.
SURFACE = re.compile(r"^<a2ui>[ \t]*\n(.*?)^</a2ui>[ \t]*$", re.DOTALL | re.MULTILINE)
DATA = re.compile(r"^<data>[ \t]*\n(.*?)^</data>[ \t]*$", re.DOTALL | re.MULTILINE)
HANDLER = re.compile(
    r'^<handler name="([^"]+)">[ \t]*\n(.*?)^</handler>[ \t]*$',
    re.DOTALL | re.MULTILINE,
)
HOOK = re.compile(
    r'^<hook name="([^"]+)">[ \t]*\n(.*?)^</hook>[ \t]*$',
    re.DOTALL | re.MULTILINE,
)
GRANTS = re.compile(
    r"^<grants>[ \t]*\n(.*?)^</grants>[ \t]*$", re.DOTALL | re.MULTILINE
)
FILES = re.compile(r"^<files>[ \t]*\n(.*?)^</files>[ \t]*$", re.DOTALL | re.MULTILINE)
GRANTS_JSON = TypeAdapter(Grants)
FILES_JSON = TypeAdapter(dict[str, str])
MESSAGES = TypeAdapter(list[AgentToRendererMessage])


def parse_express(text: str) -> App:
    """An App from a reply with an <a2ui> surface in Express, <data> as JSON, <handler> sections, an optional <hook name="start">, and optional <grants> and <files> as JSON.

    Every problem with the reply raises ModelRetry, so the model hears it.
    """
    surface = only(SURFACE.findall(text), "<a2ui>")
    data_text = only(DATA.findall(text), "<data>")
    try:
        data = json.loads(data_text)
    except json.JSONDecodeError as error:
        raise ModelRetry(f"the <data> section is not JSON: {error}") from error
    if not isinstance(data, dict):
        raise ModelRetry("the <data> section is not a JSON object")
    return App(
        data=data,
        components=compile_surface(surface),
        handlers=handlers_of(HANDLER.findall(text)),
        grants=optional(GRANTS.findall(text), "<grants>", GRANTS_JSON, Grants()),
        files=optional(FILES.findall(text), "<files>", FILES_JSON, {}),
        hooks=hooks_of(HOOK.findall(text)),
    )


def handlers_of(
    sections: list[tuple[str, str]], kind: str = "handler"
) -> dict[str, str]:
    handlers: dict[str, str] = {}
    for name, source in sections:
        if name in handlers:
            raise ModelRetry(f"two {kind}s named '{name}'")
        # The newline before the closing tag belongs to the format, not the source.
        handlers[name] = source.removesuffix("\n")
    return handlers


def hooks_of(sections: list[tuple[str, str]]) -> dict[Literal["start"], str]:
    hooks = handlers_of(sections, "hook")
    for name in hooks:
        if name != "start":
            raise ModelRetry(f"no hook named '{name}': the one hook is 'start'")
    return {"start": hooks["start"]} if hooks else {}


def optional[T](found: list[str], tag: str, adapter: TypeAdapter[T], absent: T) -> T:
    """An optional JSON section, or `absent` when the reply has none."""
    if not found:
        return absent
    try:
        return adapter.validate_json(only(found, tag))
    except ValidationError as error:
        kind = (
            "not JSON" if error.errors()[0]["type"] == "json_invalid" else "not valid"
        )
        raise ModelRetry(f"the {tag} section is {kind}: {error}") from error


def only(found: list[str], tag: str) -> str:
    if not found:
        raise ModelRetry(f"no {tag} section (each tag goes on its own line)")
    if len(found) > 1:
        raise ModelRetry(f"more than one {tag} section")
    return found[0]


def compile_surface(express: str) -> list[dict[str, Any]]:
    try:
        messages = ExpressCompiler([CATALOG]).compile(
            express, surface_id=SURFACE_ID, version=PROTOCOL_VERSION
        )
    # A lexer error leaves the compiler as a plain SyntaxError.
    except (ExpressCompilerError, SyntaxError) as error:
        raise ModelRetry(f"the <a2ui> section does not compile: {error}") from error
    components: list[dict[str, Any]] = []
    for message in messages:
        dumped = message.model_dump(by_alias=True, exclude_none=True, mode="json")
        bodies = [body for body in dumped.values() if isinstance(body, dict)]
        if "updateDataModel" in dumped or any("dataModel" in body for body in bodies):
            raise ModelRetry(
                "set the initial data in <data>, not in the <a2ui> section"
            )
        for body in bodies:
            components += body.get("components", [])
    return components


def to_express(components: list[dict[str, Any]]) -> str:
    """The Express for a surface's components."""
    messages = [
        {
            "version": PROTOCOL_VERSION,
            "createSurface": {"surfaceId": SURFACE_ID, "catalogId": CATALOG_ID},
        },
        {
            "version": PROTOCOL_VERSION,
            "updateComponents": {"surfaceId": SURFACE_ID, "components": components},
        },
    ]
    return ExpressPromptGenerator([CATALOG]).decompile(
        MESSAGES.validate_python(messages)
    )


def to_reply(app: dict[str, Any]) -> str:
    """An app as the sections of an Express reply."""
    grants = Grants.model_validate(app.get("grants", {}))
    sections = [
        f"<a2ui>\n{to_express(app['components'])}\n</a2ui>",
        f"<data>\n{json.dumps(app['data'])}\n</data>",
        *(
            f'<handler name="{name}">\n{source}\n</handler>'
            for name, source in app["handlers"].items()
        ),
        *(
            f'<hook name="{name}">\n{source}\n</hook>'
            for name, source in app.get("hooks", {}).items()
        ),
        *(
            [f"<grants>\n{grants.model_dump_json()}\n</grants>"]
            if grants != Grants()
            else []
        ),
        *(
            [f"<files>\n{json.dumps(app['files'])}\n</files>"]
            if app.get("files")
            else []
        ),
    ]
    return "\n".join(sections)

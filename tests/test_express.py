import json
from pathlib import Path

import pytest
import yaml
from pydantic_ai import (
    ModelMessage,
    ModelResponse,
    ModelRetry,
    TextPart,
    UnexpectedModelBehavior,
)
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_monty import AsyncMonty

from haiku.love.app import App, Grants, validation_errors
from haiku.love.builder import (
    EXAMPLE,
    EXPRESS_INSTRUCTIONS,
    INSTRUCTIONS,
    build,
    builder,
)
from haiku.love.express import compile_surface, parse_express, to_express, to_reply
from haiku.love.host import Fixture, Host
from haiku.love.interaction import Fill, Press, play

APPS = Path(__file__).parent / "apps"
TODO = yaml.safe_load((APPS / "todo.yaml").read_text())["app"]


def reply(
    surface: str | None = None,
    data: str | None = None,
    handlers: dict[str, str] | None = None,
) -> str:
    parts = [
        f"<a2ui>\n{surface if surface is not None else to_express(TODO['components'])}\n</a2ui>",
        f"<data>\n{data if data is not None else json.dumps(TODO['data'])}\n</data>",
    ]
    for name, source in (
        handlers if handlers is not None else TODO["handlers"]
    ).items():
        parts.append(f'<handler name="{name}">\n{source}\n</handler>')
    return "Here is the app.\n\n" + "\n\n".join(parts)


def test_a_reply_parses_into_the_app_it_describes():
    assert parse_express(reply()) == App.model_validate(TODO)


def test_each_handler_section_becomes_a_handler():
    handlers = {
        "add": TODO["handlers"]["add"],
        "clear": "def handle(state, event):\n    return {**state, 'items': []}\n",
    }

    assert parse_express(reply(handlers=handlers)).handlers == handlers


@pytest.mark.parametrize(
    "text, message",
    [
        (reply().replace("<a2ui>", "").replace("</a2ui>", ""), "no <a2ui> section"),
        (
            reply() + '\n<a2ui>\nroot = Text("x")\n</a2ui>',
            "more than one <a2ui> section",
        ),
        (reply().replace("<data>", "").replace("</data>", ""), "no <data> section"),
        (reply() + "\n<data>\n{}\n</data>", "more than one <data> section"),
        (reply(data="{draft: ''}"), "the <data> section is not JSON"),
        (reply(data="[1, 2]"), "the <data> section is not a JSON object"),
        (
            reply()
            + '\n<handler name="add">\ndef handle(state, event):\n    return state\n</handler>',
            "two handlers named 'add'",
        ),
        (reply(surface="root = Column(["), "the <a2ui> section does not compile"),
        (
            reply(surface="root = Text($/items.name)"),
            "the <a2ui> section does not compile",
        ),
        (
            reply(surface=to_express(TODO["components"]) + '\n$/draft = "x"'),
            "set the initial data in <data>",
        ),
        (
            reply() + "\n<grants>\n{files: true}\n</grants>",
            "the <grants> section is not JSON",
        ),
        (
            reply() + '\n<grants>\n{"network": true}\n</grants>',
            "the <grants> section is not valid",
        ),
        (
            reply() + "\n<grants>\n{}\n</grants>\n<grants>\n{}\n</grants>",
            "more than one <grants> section",
        ),
        (
            reply() + "\n<files>\n{}\n</files>\n<files>\n{}\n</files>",
            "more than one <files> section",
        ),
        (reply() + "\n<files>\n[1]\n</files>", "the <files> section is not valid"),
        (
            reply() + '\n<hook name="open">\nx\n</hook>',
            "no hook named 'open': the one hook is 'start'",
        ),
        (
            reply()
            + '\n<hook name="start">\nx\n</hook>\n<hook name="start">\nx\n</hook>',
            "two hooks named 'start'",
        ),
    ],
    ids=[
        "no surface",
        "two surfaces",
        "no data",
        "two data",
        "data not JSON",
        "data not an object",
        "repeated handler",
        "surface does not compile",
        "surface does not tokenize",
        "data set in Express",
        "grants not JSON",
        "grants not valid",
        "two grants",
        "two files",
        "files not text",
        "unknown hook",
        "repeated hook",
    ],
)
def test_a_malformed_reply_is_sent_back(text: str, message: str):
    with pytest.raises(ModelRetry, match=message):
        parse_express(text)


def replying(*texts: str) -> tuple[FunctionModel, list[int]]:
    sent: list[int] = []

    def respond(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        text = texts[min(len(sent), len(texts) - 1)]
        sent.append(1)
        return ModelResponse(parts=[TextPart(text)])

    return FunctionModel(respond), sent


COUNTER = yaml.safe_load((APPS / "counter.yaml").read_text())["app"]


async def test_build_in_express_mode(pool: AsyncMonty):
    model, sent = replying(to_reply(COUNTER))

    app = await build(
        builder(model, output="express"), pool, "A counter", grants=Grants()
    )

    assert app == App.model_validate(COUNTER)
    assert len(sent) == 1


async def test_a_malformed_reply_is_retried(pool: AsyncMonty):
    model, sent = replying("Here it is, no sections.", to_reply(COUNTER))

    app = await build(
        builder(model, output="express"), pool, "A counter", grants=Grants()
    )

    assert app == App.model_validate(COUNTER)
    assert len(sent) == 2


async def test_an_invalid_app_is_retried(pool: AsyncMonty):
    broken = to_reply({**COUNTER, "handlers": {}})
    model, sent = replying(broken, to_reply(COUNTER))

    app = await build(
        builder(model, output="express"), pool, "A counter", grants=Grants()
    )

    assert app == App.model_validate(COUNTER)
    assert len(sent) == 2


async def test_replies_that_stay_wrong_exhaust_the_retries(pool: AsyncMonty):
    model, sent = replying("still no sections")

    with pytest.raises(UnexpectedModelBehavior):
        await build(
            builder(model, retries=2, output="express"),
            pool,
            "A counter",
            grants=Grants(),
        )

    assert len(sent) == 3


def test_each_prompt_holds_only_its_own_syntax():
    assert '"@path"' not in EXPRESS_INSTRUCTIONS
    assert "<a2ui>" in EXPRESS_INSTRUCTIONS
    assert "<a2ui>" not in INSTRUCTIONS
    assert to_reply(EXAMPLE) in EXPRESS_INSTRUCTIONS
    assert '<hook name="start">' in EXPRESS_INSTRUCTIONS
    assert '"hooks"' not in EXPRESS_INSTRUCTIONS
    assert "`hooks`" in INSTRUCTIONS


def test_a_reply_round_trips_through_to_reply():
    assert parse_express(to_reply(TODO)) == App.model_validate(TODO)


def test_a_map_round_trips_with_and_without_its_click():
    places = yaml.safe_load(
        (Path(__file__).parent / "apps" / "places.yaml").read_text()
    )["app"]
    shown = {
        **places,
        "components": [
            {"id": "root", "component": "Column", "children": ["map"]},
            {"id": "map", "component": "Map", "data": {"@path": "/places"}},
        ],
    }

    for app in (places, shown):
        assert parse_express(to_reply(app)) == App.model_validate(app)


async def test_the_express_checkbox_check_disables_until_ticked(pool: AsyncMonty):
    surface = (
        "root = Column([terms, submit])\n"
        'terms = CheckBox("I accept", $/accepted)\n'
        'submit = Button(label, _, Event("go"), [?and([$/accepted, true], "Accept")])\n'
        'label = Text("Go")'
    )
    app = App(
        data={"accepted": False, "done": False},
        components=compile_surface(surface),
        handlers={
            "go": "def handle(state, event):\n    return {**state, 'done': True}\n"
        },
    )

    assert await validation_errors(pool, app) == []
    played = await play(
        pool,
        app,
        [
            Press(press="go", disabled=True),
            Fill(fill="/accepted", value=True),
            Press(press="go"),
        ],
        Host(Fixture(), app),
    )
    assert played.failure is None
    assert played.state["done"] is True


def test_closing_tags_inside_values_do_not_end_a_section():
    app = {
        **TODO,
        "data": {**TODO["data"], "note": "write </data> and </a2ui> literally"},
        "handlers": {
            "add": 'def handle(state, event):\n    return {**state, "draft": "</handler>"}\n'
        },
    }

    assert parse_express(to_reply(app)) == App.model_validate(app)


def test_a_tag_must_stand_on_its_own_line():
    inline = reply().replace("<data>\n", "<data>").replace("\n</data>", "</data>")

    with pytest.raises(ModelRetry, match="no <data> section .*own line"):
        parse_express(inline)


@pytest.mark.parametrize(
    "source",
    [
        "def handle(state, event):\n    return state",
        "def handle(state, event):\n    return state\n",
    ],
    ids=["without a final newline", "with a final newline"],
)
def test_a_handler_round_trips_exactly(source: str):
    app = {**TODO, "handlers": {"add": source}}

    assert parse_express(to_reply(app)).handlers == {"add": source}


def test_grants_and_files_round_trip():
    app = {
        **TODO,
        "grants": {"files": True, "fetch": ["https://a.example"], "complete": False},
        "files": {"a.txt": "one\ntwo\n", "b.txt": "three"},
    }

    assert parse_express(to_reply(app)) == App.model_validate(app)


def test_a_start_hook_round_trips():
    app = {**TODO, "hooks": {"start": "def handle(state, event):\n    return state"}}

    assert parse_express(to_reply(app)) == App.model_validate(app)
    assert "<hook" not in to_reply(TODO)


def test_a_file_holding_section_tags_round_trips():
    text = '<grants>\n{"complete": true}\n</grants>\n</files>\n<handler name="x">\n'
    app = {**TODO, "files": {"a.txt": text}}

    assert parse_express(to_reply(app)) == App.model_validate(app)


def test_a_reply_without_grants_or_files_has_neither_section():
    for app in (TODO, {**TODO, "grants": {}, "files": {}}):
        assert "<grants>" not in to_reply(app)
        assert "<files>" not in to_reply(app)

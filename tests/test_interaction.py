from pathlib import Path
from typing import Any

import pytest
import yaml
from pydantic_monty import AsyncMonty

from haiku.love.app import App
from haiku.love.host import Fixture, Host
from haiku.love.interaction import Fill, NotReachable, Press, Rejected, Script, play
from haiku.love.runtime import HandlerFailed

APPS = Path(__file__).parent / "apps"

COUNTER = yaml.safe_load((APPS / "counter.yaml").read_text())
TODO = yaml.safe_load((APPS / "todo.yaml").read_text())


def loaded(case: dict[str, Any]) -> tuple[App, Host]:
    host = Host(
        Fixture.model_validate(case.get("fixture", {})), grants=case.get("grants", [])
    )
    return App.model_validate(case["app"]), host


@pytest.mark.parametrize("path", sorted(APPS.glob("*.yaml")), ids=lambda p: p.stem)
async def test_the_shared_apps_behave(pool: AsyncMonty, path: Path):
    case = yaml.safe_load(path.read_text())
    app, host = loaded(case)

    played = await play(pool, app, Script.validate_python(case["script"]), host)

    assert played.failure is None
    assert played.state == case["state"]
    assert host.files == case.get("files", {})


async def test_a_press_without_a_button_is_not_reachable(pool: AsyncMonty):
    app, host = loaded(COUNTER)

    played = await play(pool, app, [Press(press="reset")], host)

    assert played.failure == NotReachable(step=0, message="no component sends 'reset'")
    assert played.state == {"count": 0}


async def test_a_press_past_the_last_instance_is_not_reachable(pool: AsyncMonty):
    case = {**TODO, "app": {**TODO["app"], "data": {"draft": "", "items": []}}}
    case["app"]["handlers"] = {
        **TODO["app"]["handlers"],
        "remove": "def handle(state, event):\n    return state\n",
    }
    case["app"]["components"] = [
        {
            "id": "root",
            "component": "Column",
            "children": ["draft", "add", "items", "remove"],
        },
        *[c for c in TODO["app"]["components"] if c["id"] != "root"],
        {"id": "remove_label", "component": "Text", "text": "Remove"},
        {
            "id": "remove",
            "component": "Button",
            "child": "remove_label",
            "action": {"event": {"name": "remove"}},
        },
    ]
    app, host = loaded(case)

    played = await play(pool, app, [Press(press="remove", item=1)], host)

    assert played.failure == NotReachable(
        step=0, message="'remove' is sent by 1 component, not 2"
    )


async def test_a_press_inside_a_list_sends_that_items_context(pool: AsyncMonty):
    case = {**TODO, "app": {**TODO["app"]}}
    case["app"]["data"] = {"draft": "", "items": [{"text": "milk"}, {"text": "eggs"}]}
    case["app"]["components"] = [
        *[c for c in TODO["app"]["components"] if c["id"] not in {"item", "item_done"}],
        {"id": "item", "component": "Row", "children": ["item_text", "pick"]},
        {"id": "pick_label", "component": "Text", "text": "Pick"},
        {
            "id": "pick",
            "component": "Button",
            "child": "pick_label",
            "action": {
                "event": {"name": "pick", "context": {"text": {"@path": "text"}}}
            },
        },
    ]
    case["app"]["handlers"] = {
        "add": TODO["app"]["handlers"]["add"],
        "pick": "def handle(state, event):\n    return {**state, 'draft': event['text']}\n",
    }
    app, host = loaded(case)

    played = await play(pool, app, [Press(press="pick", item=1)], host)

    assert played.failure is None
    assert played.state["draft"] == "eggs"


async def test_a_fill_without_an_input_is_not_reachable(pool: AsyncMonty):
    app, host = loaded(COUNTER)

    played = await play(pool, app, [Fill(fill="/count", value=5)], host)

    assert played.failure == NotReachable(
        step=0, message="no input is bound to '/count'"
    )
    assert played.state == {"count": 0}


async def test_a_fill_on_an_input_with_a_fixed_value_is_not_reachable(
    pool: AsyncMonty,
):
    app = App(
        data={"name": ""},
        components=[
            {"id": "root", "component": "TextField", "label": "Name", "value": "fixed"}
        ],
        handlers={},
    )

    played = await play(
        pool, app, [Fill(fill="/name", value="Ada")], Host(Fixture(), [])
    )

    assert played.failure == NotReachable(
        step=0, message="no input is bound to '/name'"
    )


async def test_play_stops_at_the_first_failing_handler(pool: AsyncMonty):
    case = {**COUNTER, "app": {**COUNTER["app"]}}
    case["app"]["handlers"] = {
        **COUNTER["app"]["handlers"],
        "decrement": "def handle(state, event):\n    return 1 / 0\n",
    }
    app, host = loaded(case)

    played = await play(
        pool,
        app,
        [Press(press="decrement"), Press(press="increment")],
        host,
    )

    assert isinstance(played.failure, HandlerFailed)
    assert played.failure.handler == "decrement"
    assert played.state == {"count": 0}


def button(action: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        {"id": "go", "component": "Button", "child": "go_label", "action": action},
        {"id": "go_label", "component": "Text", "text": "Go"},
    ]


async def test_a_press_inside_tabs_is_reached(pool: AsyncMonty):
    app = App(
        data={"count": 0},
        components=[
            {
                "id": "root",
                "component": "Tabs",
                "tabs": [{"title": "Main", "child": "go"}],
            },
            *button({"event": {"name": "go"}}),
        ],
        handlers={"go": "def handle(state, event):\n    return {'count': 1}\n"},
    )

    played = await play(pool, app, [Press(press="go")], Host(Fixture(), []))

    assert played.failure is None
    assert played.state == {"count": 1}


async def test_a_press_the_renderer_rejects_runs_no_handler(pool: AsyncMonty):
    app = App(
        data={"n": 1},
        components=[
            {"id": "root", "component": "Column", "children": ["go"]},
            *button({"event": {"name": "go", "userMessage": {"@path": "/n"}}}),
        ],
        handlers={"go": "def handle(state, event):\n    return {'n': 2}\n"},
    )

    played = await play(pool, app, [Press(press="go")], Host(Fixture(), []))

    assert isinstance(played.failure, NotReachable)
    assert "rejected" in played.failure.message
    assert played.state == {"n": 1}


def nested_field(handler: str) -> App:
    return App(
        data={"a": {"b": ""}},
        components=[
            {"id": "root", "component": "Column", "children": ["field", "go"]},
            {
                "id": "field",
                "component": "TextField",
                "label": "B",
                "value": {"@path": "/a/b"},
            },
            *button({"event": {"name": "go"}}),
        ],
        handlers={"go": handler},
    )


async def test_a_new_state_the_renderer_rejects_fails_the_step(pool: AsyncMonty):
    app = nested_field("def handle(state, event):\n    return {'a': 1}\n")

    played = await play(
        pool,
        app,
        [Press(press="go"), Fill(fill="/a/b", value="x")],
        Host(Fixture(), []),
    )

    assert isinstance(played.failure, Rejected)
    assert played.failure.step in {0, 1}
    assert len(played.states) == played.failure.step


async def test_play_records_the_state_after_each_step(pool: AsyncMonty):
    app, host = loaded(COUNTER)

    played = await play(
        pool, app, [Press(press="increment"), Press(press="increment")], host
    )

    assert played.states == [{"count": 1}, {"count": 2}]


async def test_each_recorded_state_keeps_its_own_values(pool: AsyncMonty):
    app = App(
        data={"name": ""},
        components=[
            {
                "id": "root",
                "component": "TextField",
                "label": "Name",
                "value": {"@path": "/name"},
            }
        ],
        handlers={},
    )

    played = await play(
        pool,
        app,
        [Fill(fill="/name", value="Ada"), Fill(fill="/name", value="Grace")],
        Host(Fixture(), []),
    )

    assert played.states == [{"name": "Ada"}, {"name": "Grace"}]

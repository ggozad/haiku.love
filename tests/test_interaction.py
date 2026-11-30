from pathlib import Path
from typing import Any

import pytest
import yaml
from pydantic import ValidationError
from pydantic_monty import AsyncMonty

from haiku.love.app import MAX_FILE_BYTES, App
from haiku.love.host import Fixture, Host
from haiku.love.interaction import (
    Fill,
    NotReachable,
    Pick,
    Press,
    Rejected,
    Script,
    Upload,
    play,
)
from haiku.love.runtime import HandlerFailed

APPS = Path(__file__).parent / "apps"

COUNTER = yaml.safe_load((APPS / "counter.yaml").read_text())
TODO = yaml.safe_load((APPS / "todo.yaml").read_text())


def loaded(case: dict[str, Any]) -> tuple[App, Host]:
    app = App.model_validate(case["app"])
    return app, Host(Fixture.model_validate(case.get("fixture", {})), app)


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


@pytest.mark.parametrize(("item", "which"), [(1, "2"), (-2, "2 from the end")])
async def test_a_press_past_the_last_instance_is_not_reachable(
    pool: AsyncMonty, item: int, which: str
):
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

    played = await play(pool, app, [Press(press="remove", item=item)], host)

    assert played.failure == NotReachable(
        step=0, message=f"'remove' is sent by 1 component, not {which}"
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
        pool, app, [Fill(fill="/name", value="Ada")], Host(Fixture(), app)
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

    played = await play(pool, app, [Press(press="go")], Host(Fixture(), app))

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

    played = await play(pool, app, [Press(press="go")], Host(Fixture(), app))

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
        Host(Fixture(), app),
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
        Host(Fixture(), app),
    )

    assert played.states == [{"name": "Ada"}, {"name": "Grace"}]


SIGNUP = yaml.safe_load((APPS / "signup.yaml").read_text())


async def test_a_press_on_a_button_disabled_by_its_checks_fails(pool: AsyncMonty):
    app, host = loaded(SIGNUP)

    played = await play(pool, app, [Press(press="register")], host)

    assert isinstance(played.failure, NotReachable)
    assert played.failure.message.startswith("'register' is disabled:")
    assert "A name is required" in played.failure.message
    assert played.state["registered"] is None


async def test_expecting_a_disabled_button_that_is_enabled_fails(pool: AsyncMonty):
    app, host = loaded(COUNTER)

    played = await play(pool, app, [Press(press="increment", disabled=True)], host)

    assert played.failure == NotReachable(step=0, message="'increment' is enabled")
    assert played.state == {"count": 0}


def modal_app(clear_in: str) -> App:
    text = lambda id, t: {"id": id, "component": "Text", "text": t}  # noqa: E731
    clear = {
        "id": "clear",
        "component": "Button",
        "child": "clear_label",
        "action": {"event": {"name": "clear"}},
    }
    open_button = {
        "id": "open",
        "component": "Button",
        "child": "open_label",
        "action": {"event": {"name": "noop"}},
    }
    components = [
        {"id": "root", "component": "Column", "children": ["modal"]},
        {"id": "modal", "component": "Modal", "trigger": "open", "content": "body"},
        text("open_label", "Clear all"),
        {"id": "body", "component": "Column", "children": ["sure"]},
        text("sure", "Sure?"),
        text("clear_label", "Yes"),
    ]
    if clear_in == "content":
        components[3]["children"].append("clear")
        components += [clear, open_button]
    elif clear_in == "trigger":
        components[1]["trigger"] = "clear"
        components = [c for c in components if c["id"] != "open_label"] + [clear]
    else:
        components[0]["children"].append("clear")
        components += [clear, open_button]
    noop = "def handle(state, event):\n    return state\n"
    return App(
        data={"items": [1]},
        components=components,
        handlers={
            "clear": "def handle(state, event):\n    return {'items': []}\n",
            "noop": noop,
        },
    )


@pytest.mark.parametrize(
    "clear_in, reached",
    [("content", True), ("trigger", False), ("outside", False)],
)
async def test_a_press_within_a_modal_needs_the_modal_content(
    pool: AsyncMonty, clear_in: str, reached: bool
):
    app = modal_app(clear_in)
    played = await play(
        pool, app, [Press(press="clear", within="Modal")], Host(Fixture(), app)
    )

    if reached:
        assert played.failure is None
        assert played.state == {"items": []}
    else:
        assert played.failure == NotReachable(
            step=0, message="no component within a Modal sends 'clear'"
        )


async def test_a_press_within_a_card(pool: AsyncMonty):
    app = App(
        data={"n": 0},
        components=[
            {"id": "root", "component": "Card", "child": "go"},
            *button({"event": {"name": "go"}}),
        ],
        handlers={"go": "def handle(state, event):\n    return {'n': 1}\n"},
    )

    played = await play(
        pool, app, [Press(press="go", within="Card")], Host(Fixture(), app)
    )

    assert played.failure is None


async def test_play_starts_from_the_start_hooks_state(pool: AsyncMonty):
    app, host = loaded(yaml.safe_load((APPS / "log.yaml").read_text()))

    played = await play(pool, app, [Fill(fill="/entry", value="second")], host)

    assert played.start == {"entry": "", "log": "first\n"}
    assert played.state == {"entry": "second", "log": "first\n"}


async def test_a_failing_start_hook_fails_the_run_before_any_step(pool: AsyncMonty):
    app, host = loaded(COUNTER)
    app.hooks = {"start": "def handle(state, event):\n    return 1 / 0\n"}

    played = await play(pool, app, [Press(press="increment")], host)

    assert isinstance(played.failure, HandlerFailed)
    assert played.failure.handler == "hooks.start"
    assert (played.start, played.state, played.states) == (
        {"count": 0},
        {"count": 0},
        [],
    )


UPLOAD = yaml.safe_load((APPS / "upload.yaml").read_text())


async def test_an_upload_stores_the_file_and_runs_the_uploads_action(
    pool: AsyncMonty,
):
    app, host = loaded(UPLOAD)

    played = await play(
        pool, app, [Upload(upload="/file", name="a.txt", content="text")], host
    )

    assert played.failure is None
    assert played.state == {"file": "a.txt", "summary": "A short text."}
    assert host.prompts == ["Summarize: text"]


async def test_an_upload_without_a_file_upload_bound_there_is_not_reachable(
    pool: AsyncMonty,
):
    app, host = loaded(UPLOAD)

    played = await play(
        pool, app, [Upload(upload="/other", name="a.txt", content="x")], host
    )

    assert played.failure == NotReachable(
        step=0, message="no FileUpload is bound to '/other'"
    )


async def test_an_upload_over_the_size_limit_stores_nothing(pool: AsyncMonty):
    app, host = loaded(UPLOAD)
    content = "x" * (MAX_FILE_BYTES + 1)

    played = await play(
        pool, app, [Upload(upload="/file", name="a.txt", content=content)], host
    )

    assert played.failure == Rejected(
        step=0, message=f"the file is over {MAX_FILE_BYTES} bytes"
    )
    assert (host.files, host.prompts) == ({}, [])


async def test_a_press_reaches_buttons_only(pool: AsyncMonty):
    app, host = loaded(UPLOAD)

    played = await play(pool, app, [Press(press="summarize", item=1)], host)

    assert played.failure == NotReachable(
        step=0, message="'summarize' is sent by 1 component, not 2"
    )


PLACES = yaml.safe_load((APPS / "places.yaml").read_text())


async def test_a_pick_on_the_map_writes_the_rounded_place_and_runs_the_action_once(
    pool: AsyncMonty,
):
    app, host = loaded(PLACES)

    played = await play(
        pool, app, [Pick(pick="/picked", lat=-0.0000001, lng=1.23456789)], host
    )

    assert played.failure is None
    assert played.state["picked"] == {"lat": 0, "lng": 1.234568}
    assert played.state["places"][-1] == {"lat": 0, "lng": 1.234568}
    assert played.state["count"] == 4


async def test_a_pick_on_a_marker_writes_its_place_and_its_index_in_the_list(
    pool: AsyncMonty,
):
    app, host = loaded(PLACES)

    played = await play(pool, app, [Pick(pick="/picked", index=2)], host)

    assert played.failure is None
    assert played.state["picked"] == {"lat": 38.25, "lng": 21.73, "index": 2}
    assert [p["label"] for p in played.state["places"]] == ["Acropolis", "Lost"]


@pytest.mark.parametrize("index", [1, 3])
async def test_a_pick_on_an_item_that_is_not_a_marker_is_not_reachable(
    pool: AsyncMonty, index: int
):
    app, host = loaded(PLACES)

    played = await play(pool, app, [Pick(pick="/picked", index=index)], host)

    assert played.failure == NotReachable(
        step=0, message=f"the Map bound to '/picked' has no marker at index {index}"
    )


async def test_a_pick_without_a_map_bound_there_is_not_reachable(pool: AsyncMonty):
    app, host = loaded(PLACES)

    played = await play(pool, app, [Pick(pick="/other", lat=1, lng=2)], host)

    assert played.failure == NotReachable(step=0, message="no Map is bound to '/other'")


async def test_a_pick_reaches_a_map_bound_relative_to_a_list_item(pool: AsyncMonty):
    case = {**PLACES, "app": {**PLACES["app"]}}
    case["app"]["data"] = {
        "trips": [
            {"places": [], "picked": None},
            {"places": [{"lat": 1, "lng": 2}], "picked": None},
        ]
    }
    case["app"]["components"] = [
        {
            "id": "root",
            "component": "List",
            "children": {"path": "/trips", "componentId": "map"},
        },
        {
            "id": "map",
            "component": "Map",
            "data": {"@path": "places"},
            "value": {"@path": "picked"},
            "action": {
                "event": {"name": "pick", "context": {"at": {"@path": "picked"}}}
            },
        },
    ]
    case["app"]["handlers"] = {
        "pick": "def handle(state, event):\n    return {**state, 'last': event['at']}\n"
    }
    app, host = loaded(case)

    played = await play(pool, app, [Pick(pick="/trips/1/picked", index=0)], host)

    assert played.failure is None
    assert played.state["trips"][1]["picked"] == {"lat": 1, "lng": 2, "index": 0}
    assert played.state["last"] == {"lat": 1, "lng": 2, "index": 0}


@pytest.mark.parametrize(
    "step",
    [
        {"pick": "/p", "lat": 1, "lng": 2, "index": 0},
        {"pick": "/p"},
        {"pick": "/p", "lat": 1},
        {"pick": "/p", "lng": 1, "index": 0},
        {"pick": "/p", "index": -1},
        {"pick": "/p", "index": 1.5},
        {"pick": "/p", "index": True},
        {"pick": "/p", "index": "1"},
        {"pick": "/p", "lat": 90.1, "lng": 0},
        {"pick": "/p", "lat": 0, "lng": -180.1},
        {"pick": "/p", "lat": float("nan"), "lng": 0},
        {"pick": "/p", "lat": "1", "lng": 0},
    ],
)
def test_a_pick_gives_lat_and_lng_in_range_or_an_index(step: dict[str, Any]):
    with pytest.raises(ValidationError):
        Script.validate_python([step])


def test_a_pick_takes_integer_coordinates():
    assert Script.validate_python([{"pick": "/p", "lat": 90, "lng": -180}]) == [
        Pick(pick="/p", lat=90, lng=-180)
    ]

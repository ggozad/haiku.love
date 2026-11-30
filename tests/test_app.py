from pathlib import Path
from typing import Any

import pytest
import yaml
from pydantic import ValidationError
from pydantic_monty import AsyncMonty

from haiku.love.app import (
    CATALOG,
    FILE_NAME,
    MAX_FILE_BYTES,
    App,
    Grants,
    beyond,
    clicked,
    coordinate,
    file_name,
    markers,
    origin,
    validation_errors,
    without_validators,
)

APPS = Path(__file__).parent / "apps"
GRANTS = yaml.safe_load((Path(__file__).parent / "grants.yaml").read_text())

BUTTON = [
    {
        "id": "root",
        "component": "Button",
        "child": "label",
        "action": {"event": {"name": "go"}},
    },
    {"id": "label", "component": "Text", "text": "Go"},
]
HANDLE = "def handle(state, event):\n    return state\n"


async def test_the_shared_apps_are_valid(pool: AsyncMonty):
    for path in APPS.glob("*.yaml"):
        app = App.model_validate(yaml.safe_load(path.read_text())["app"])

        assert await validation_errors(pool, app) == [], path.name


async def test_a2ui_errors_are_reported(pool: AsyncMonty):
    app = App(
        data={},
        components=[{"id": "root", "component": "Text", "txt": "hi"}],
        handlers={},
    )

    errors = await validation_errors(pool, app)

    assert errors
    assert all(error.startswith("A2UI:") for error in errors)


async def test_an_action_without_a_handler_is_reported(pool: AsyncMonty):
    app = App(data={}, components=BUTTON, handlers={})

    assert await validation_errors(pool, app) == ["action 'go' has no handler"]


async def test_a_handler_with_a_syntax_error_is_reported(pool: AsyncMonty):
    app = App(data={}, components=BUTTON, handlers={"go": "def handle(state, event)\n"})

    [error] = await validation_errors(pool, app)

    assert error.startswith("handler 'go': SyntaxError")


async def test_a_handler_that_does_not_define_handle_is_reported(pool: AsyncMonty):
    app = App(data={}, components=BUTTON, handlers={"go": "x = 1\n"})

    [error] = await validation_errors(pool, app)

    assert error.startswith("handler 'go': NameError")


async def test_a_valid_app_has_no_errors(pool: AsyncMonty):
    app = App(data={}, components=BUTTON, handlers={"go": HANDLE})

    assert await validation_errors(pool, app) == []


async def test_a_modal_trigger_placed_elsewhere_too_is_reported(pool: AsyncMonty):
    components = [
        {"id": "root", "component": "Column", "children": ["row", "modal"]},
        {"id": "row", "component": "Row", "children": ["edit"]},
        {
            "id": "edit",
            "component": "Button",
            "child": "label",
            "action": {"event": {"name": "go"}},
        },
        {"id": "label", "component": "Text", "text": "Edit"},
        {"id": "modal", "component": "Modal", "trigger": "edit", "content": "body"},
        {"id": "body", "component": "Text", "text": "Editing"},
    ]
    app = App(data={}, components=components, handlers={"go": HANDLE})

    assert await validation_errors(pool, app) == [
        "component 'edit' is placed more than once, by row.children[0] and modal.trigger: "
        "a component goes in one place. A Modal shows its trigger where the "
        "Modal is placed."
    ]


async def test_a_component_with_two_parents_is_reported(pool: AsyncMonty):
    components = [
        {"id": "root", "component": "Column", "children": ["a", "b"]},
        {"id": "a", "component": "Card", "child": "shared"},
        {"id": "b", "component": "Card", "child": "shared"},
        {"id": "shared", "component": "Text", "text": "hi"},
    ]
    app = App(data={}, components=components, handlers={})

    assert await validation_errors(pool, app) == [
        "component 'shared' is placed more than once, by a.child and b.child: "
        "a component goes in one place."
    ]


async def test_a_malformed_action_is_reported_not_raised(pool: AsyncMonty):
    components = [
        {
            "id": "root",
            "component": "Button",
            "child": "label",
            "action": {"event": {}},
        },
        {"id": "label", "component": "Text", "text": "Go"},
    ]
    app = App(data={}, components=components, handlers={})

    errors = await validation_errors(pool, app)

    assert errors
    assert all(error.startswith("A2UI:") for error in errors)


LABEL = {"id": "l", "component": "Text", "text": "Go"}


def button(**fields: Any) -> list[dict[str, Any]]:
    return [{"id": "root", "component": "Button", "child": "l", **fields}, LABEL]


@pytest.mark.parametrize(
    "components, expected",
    [
        (
            button(action={"event": {"name": "go"}}, id_note=""),
            [
                "A2UI: component 'root' id_note: Additional properties are not allowed: "
                "unrecognized key(s) in object: 'id_note' (extra inputs are not permitted)"
            ],
        ),
        (
            button(action={"event": {"name": "go", "args": {}}}),
            [
                "A2UI: component 'root' action.event.args: Additional properties are not "
                "allowed: unrecognized key(s) in object: 'args' (extra inputs are not permitted)"
            ],
        ),
        (
            [
                {
                    "id": "root",
                    "component": "Button",
                    "action": {"event": {"name": "go"}},
                }
            ],
            ["A2UI: component 'root': 'child' is a required property"],
        ),
        (
            [
                {
                    "id": "root",
                    "component": "Column",
                    "children": [{"id": "x", "component": "Text", "text": "a"}],
                }
            ],
            [
                "A2UI: component 'root' children.0: Expected string, received object "
                "(input should be a valid string)",
                "A2UI: component 'root' children: Expected dictionary or instance of "
                "TemplateChildList, received array (input should be a valid dictionary or "
                "instance of TemplateChildList)",
            ],
        ),
        (
            button(
                action={
                    "event": {"name": "go"},
                    "functionCall": {"call": "openUrl", "args": {}},
                }
            ),
            [
                "A2UI: component 'root' action.functionCall: Additional properties are not "
                "allowed: unrecognized key(s) in object: 'functionCall' (extra inputs are not "
                "permitted)",
                "A2UI: component 'root' action.event: Additional properties are not allowed: "
                "unrecognized key(s) in object: 'event' (extra inputs are not permitted)",
            ],
        ),
        (
            button(action={}),
            [
                "A2UI: component 'root': 'action.event' is a required property",
                "A2UI: component 'root': 'action.functionCall' is a required property",
            ],
        ),
        (
            [
                {
                    "id": "root",
                    "component": "Tabs",
                    "tabs": [{"title": "A", "child": "l", "x": 1}],
                },
                LABEL,
            ],
            [
                "A2UI: component 'root' tabs.0.x: Additional properties are not allowed: "
                "unrecognized key(s) in object: 'x' (extra inputs are not permitted)"
            ],
        ),
        (
            [{"id": "root", "component": "Column", "children": ["nope"]}],
            [
                "A2UI: Dangling reference: Component 'root' references non-existent component "
                "'nope' in field 'children[0]'"
            ],
        ),
        (
            [
                {"id": "root", "component": "Text", "text": "a"},
                {"id": "root", "component": "Text", "text": "b"},
            ],
            ["A2UI: Duplicate component ID 'root' in update payload."],
        ),
        (
            [{"component": "Text", "text": "a"}],
            [
                "A2UI: Component update payload is missing an 'id' / missing required 'id' field."
            ],
        ),
        (
            [{"id": "root", "text": "a"}],
            ["A2UI: Cannot create component root without a type."],
        ),
    ],
    ids=[
        "extra key",
        "event action with an extra key",
        "missing required property",
        "nested child object",
        "both event and functionCall",
        "neither event nor functionCall",
        "nested property path",
        "dangling reference",
        "duplicate id",
        "no id",
        "no type",
    ],
)
async def test_a2ui_errors_read_one_line_per_problem(
    pool: AsyncMonty, components: list[dict[str, Any]], expected: list[str]
):
    app = App(data={}, components=components, handlers={"go": HANDLE})

    assert await validation_errors(pool, app) == expected


async def test_an_event_action_drops_the_function_call_alternative(pool: AsyncMonty):
    app = App(
        data={},
        components=button(action={"event": {"name": "go"}, "context": {}}),
        handlers={"go": HANDLE},
    )

    assert await validation_errors(pool, app) == [
        "A2UI: component 'root' action.context: Additional properties are not allowed: "
        "unrecognized key(s) in object: 'context' (extra inputs are not permitted)"
    ]


async def test_a_function_call_action_drops_the_event_alternative(pool: AsyncMonty):
    app = App(
        data={},
        components=button(
            action={"functionCall": {"call": "openUrl", "args": {}}, "x": 1}
        ),
        handlers={},
    )

    errors = await validation_errors(pool, app)

    assert errors
    assert not any("action.event" in error for error in errors)


def test_an_unclosed_validator_segment_is_kept():
    assert without_validators("a.list[b.c: problem", set()) == (
        "a.list[b.c: problem",
        set(),
    )


async def test_each_failing_component_gets_its_own_lines(pool: AsyncMonty):
    def bad(id: str) -> dict[str, Any]:
        return {
            "id": id,
            "component": "Button",
            "child": {"id": "x"},
            "action": {"event": {"name": "go"}},
        }

    app = App(
        data={},
        components=[
            {"id": "root", "component": "Column", "children": ["a", "b"]},
            bad("a"),
            bad("b"),
        ],
        handlers={"go": HANDLE},
    )

    assert await validation_errors(pool, app) == [
        "A2UI: component 'a' child: Expected string, received object "
        "(input should be a valid string)",
        "A2UI: component 'b' child: Expected string, received object "
        "(input should be a valid string)",
    ]


async def test_a_property_name_with_brackets_is_kept(pool: AsyncMonty):
    app = App(
        data={},
        components=button(action={"event": {"name": "go"}}, **{"items[0]": 1}),
        handlers={"go": HANDLE},
    )

    [error] = await validation_errors(pool, app)

    assert "'items[0]'" in error
    assert "component 'root' items[0]:" in error


async def test_formatting_never_hides_every_line_of_an_error(pool: AsyncMonty):
    app = App(
        data={},
        components=button(
            action={"event": {"name": "go"}},
            **{"function-after[ActionFunctionCallWrapper]": 1},
        ),
        handlers={"go": HANDLE},
    )

    errors = await validation_errors(pool, app)

    assert errors
    assert all(error.startswith("A2UI:") for error in errors)


async def test_a_component_id_that_is_not_a_string_is_reported(pool: AsyncMonty):
    app = App(
        data={},
        components=[
            {"id": [], "component": "Button", "child": "l", "action": {}},
            LABEL,
        ],
        handlers={},
    )

    assert await validation_errors(pool, app)


async def test_a_property_named_like_a_validator_is_kept(pool: AsyncMonty):
    app = App(
        data={},
        components=[
            {"id": "root", "component": "Column", "children": ["a", "b"]},
            {
                "id": "a",
                "component": "Button",
                "child": "l",
                "action": {"event": {"name": "go"}},
                "function-after[ActionFunctionCallWrapper]": 1,
            },
            {
                "id": "b",
                "component": "Button",
                "child": "l",
                "action": {"event": {"name": "go"}},
                "list[0]": 1,
            },
            LABEL,
        ],
        handlers={"go": HANDLE},
    )

    errors = await validation_errors(pool, app)

    assert any(
        "component 'a' function-after[ActionFunctionCallWrapper]:" in e for e in errors
    )
    assert any("component 'b' list[0]:" in e and "'list[0]'" in e for e in errors)


@pytest.mark.parametrize("url", GRANTS["origins"]["valid"])
async def test_an_origin_is_granted(pool: AsyncMonty, url: str):
    app = App(
        data={}, components=BUTTON, handlers={"go": HANDLE}, grants=Grants(fetch=[url])
    )

    assert await validation_errors(pool, app) == []


@pytest.mark.parametrize("url", GRANTS["origins"]["invalid"])
async def test_anything_but_an_origin_is_refused(pool: AsyncMonty, url: str):
    app = App(
        data={}, components=BUTTON, handlers={"go": HANDLE}, grants=Grants(fetch=[url])
    )

    assert await validation_errors(pool, app) == [
        f"grants: '{url}' is not an origin, scheme://host[:port] with http or https and nothing after"
    ]


@pytest.mark.parametrize("name", GRANTS["files"]["valid"])
async def test_a_plain_file_name_is_taken(pool: AsyncMonty, name: str):
    app = App(data={}, components=BUTTON, handlers={"go": HANDLE}, files={name: "x"})

    assert await validation_errors(pool, app) == []


@pytest.mark.parametrize("name", GRANTS["files"]["invalid"])
async def test_a_file_name_that_is_not_plain_is_refused(pool: AsyncMonty, name: str):
    app = App(data={}, components=BUTTON, handlers={"go": HANDLE}, files={name: "x"})

    assert await validation_errors(pool, app) == [
        f"file '{name}': a file name is letters, digits, '.', '_' and '-', starting with a letter or digit, at most 100 characters"
    ]


async def test_a_starting_file_over_the_size_limit_is_refused(pool: AsyncMonty):
    app = App(
        data={},
        components=BUTTON,
        handlers={"go": HANDLE},
        files={"big.txt": "é" * (MAX_FILE_BYTES // 2 + 1)},
    )

    assert await validation_errors(pool, app) == [
        f"file 'big.txt' is over {MAX_FILE_BYTES} bytes"
    ]


@pytest.mark.parametrize("grants", GRANTS["shapes"]["grants"])
def test_grants_of_the_wrong_shape_are_refused(grants: Any):
    with pytest.raises(ValidationError):
        App.model_validate(
            {"data": {}, "components": [], "handlers": {}, "grants": grants}
        )


@pytest.mark.parametrize("hooks", GRANTS["shapes"]["hooks"])
def test_hooks_of_the_wrong_shape_are_refused(hooks: Any):
    with pytest.raises(ValidationError):
        App.model_validate(
            {"data": {}, "components": [], "handlers": {}, "hooks": hooks}
        )


async def test_an_import_inside_a_handler_that_fails_is_reported(pool: AsyncMonty):
    source = "def handle(state, event):\n    import csv\n    from io import StringIO\n    return state\n"
    app = App(data={}, components=BUTTON, handlers={"go": source})

    assert await validation_errors(pool, app) == [
        "handler 'go': ModuleNotFoundError: No module named 'io'"
    ]


async def test_imports_inside_a_handler_that_succeed_are_valid(pool: AsyncMonty):
    source = "def handle(state, event):\n    import csv, json\n    from pathlib import Path\n    return state\n"
    app = App(data={}, components=BUTTON, handlers={"go": source})

    assert await validation_errors(pool, app) == []


async def test_a_start_hook_that_does_not_load_is_reported(pool: AsyncMonty):
    app = App(
        data={},
        components=BUTTON,
        handlers={"go": HANDLE},
        hooks={"start": "def handle(state)\n"},
    )

    [error] = await validation_errors(pool, app)

    assert error.startswith("hook 'start': SyntaxError")


async def test_a_start_hook_that_loads_is_valid(pool: AsyncMonty):
    app = App(
        data={}, components=BUTTON, handlers={"go": HANDLE}, hooks={"start": HANDLE}
    )

    assert await validation_errors(pool, app) == []
    assert App(data={}, components=BUTTON, handlers={}).hooks == {}


@pytest.mark.parametrize("files", GRANTS["shapes"]["files"])
def test_files_of_the_wrong_shape_are_refused(files: Any):
    with pytest.raises(ValidationError):
        App.model_validate(
            {"data": {}, "components": [], "handlers": {}, "files": files}
        )


def test_every_field_of_an_app_names_its_json_type():
    properties = App.model_json_schema()["properties"]

    assert {name: "type" in schema for name, schema in properties.items()} == {
        name: True for name in properties
    }


def test_an_app_grants_nothing_by_default():
    app = App(data={}, components=BUTTON, handlers={})

    assert app.grants == Grants(files=False, fetch=[], complete=False)
    assert app.files == {}


def test_a_urls_origin_drops_its_path_and_default_port():
    assert origin("https://weather.example/Athens?x=1") == "https://weather.example"
    assert origin("https://weather.example:443/") == "https://weather.example"
    assert origin("http://weather.example:8080/a") == "http://weather.example:8080"
    assert origin("HTTP://Weather.Example/") == "http://weather.example"


@pytest.mark.parametrize(
    "url", ["ftp://a.example", "https://u:p@a.example", "https://a.example:x", "/a"]
)
def test_a_url_without_an_http_origin_has_none(url: str):
    assert origin(url) is None


def test_beyond_names_what_grants_ask_past_the_allowed():
    asked = Grants(
        files=True, fetch=["https://a.example", "https://b.example"], complete=True
    )

    assert beyond(asked, Grants(fetch=["https://a.example"])) == [
        "files",
        "complete",
        "fetch from https://b.example",
    ]
    assert beyond(asked, asked) == []


@pytest.mark.parametrize(("uploaded", "stored"), GRANTS["uploads"])
def test_an_uploaded_name_becomes_a_plain_file_name(uploaded: str, stored: str):
    assert file_name(uploaded) == stored
    assert FILE_NAME.fullmatch(stored)


def test_the_catalog_is_the_basic_one_with_file_components():
    assert {"Button", "TextField", "FileUpload", "FileDownload"} <= set(
        CATALOG.components
    )
    assert CATALOG.catalog_id == "https://haiku.love/catalogs/app/v1/catalog.json"
    assert CATALOG.instructions


FILES = [
    {"id": "root", "component": "Column", "children": ["up", "down"]},
    {
        "id": "up",
        "component": "FileUpload",
        "label": "Upload",
        "value": {"@path": "/file"},
        "action": {"event": {"name": "go"}},
    },
    {"id": "down", "component": "FileDownload", "label": "Save", "file": "a.txt"},
]


async def test_file_components_need_the_files_grant(pool: AsyncMonty):
    app = App(data={"file": ""}, components=FILES, handlers={"go": HANDLE})

    assert await validation_errors(pool, app) == [
        "component 'up': a FileUpload needs the files grant",
        "component 'down': a FileDownload needs the files grant",
    ]
    app.grants = Grants(files=True)
    assert await validation_errors(pool, app) == []


async def test_a_file_upload_action_sends_an_event(pool: AsyncMonty):
    local = {"functionCall": {"call": "formatString", "args": {"value": "x"}}}
    calling = [{**FILES[1], "action": local} if c["id"] == "up" else c for c in FILES]
    app = App(data={}, components=calling, handlers={}, grants=Grants(files=True))

    assert await validation_errors(pool, app) == [
        "component 'up': a FileUpload's action sends an event to a handler"
    ]


async def test_a_file_upload_value_is_a_binding(pool: AsyncMonty):
    literal = [{**FILES[1], "value": "a.txt"} if c["id"] == "up" else c for c in FILES]
    app = App(
        data={},
        components=literal,
        handlers={"go": HANDLE},
        grants=Grants(files=True),
    )

    assert await validation_errors(pool, app) == [
        "component 'up': a FileUpload's value binds the path its file's name is written to"
    ]


CHARTS = yaml.safe_load((Path(__file__).parent / "charts.yaml").read_text())


def charted(props: dict[str, Any]) -> App:
    return App(
        data={"points": [], "totals": []},
        components=[
            {"id": "root", "component": "Column", "children": ["chart"]},
            {"id": "chart", "component": "Chart", **props},
        ],
        handlers={},
    )


@pytest.mark.parametrize("props", CHARTS["valid"])
async def test_an_app_takes_a_chart(pool: AsyncMonty, props: dict[str, Any]):
    assert await validation_errors(pool, charted(props)) == []


@pytest.mark.parametrize(
    ("props", "error"), [(c["props"], c["error"]) for c in CHARTS["refused"]]
)
async def test_an_app_refuses_a_chart_with_our_error(
    pool: AsyncMonty, props: dict[str, Any], error: str
):
    assert await validation_errors(pool, charted(props)) == [
        f"component 'chart': {error}"
    ]


@pytest.mark.parametrize("props", CHARTS["schema"])
async def test_an_app_refuses_a_chart_of_the_wrong_shape(
    pool: AsyncMonty, props: dict[str, Any]
):
    assert await validation_errors(pool, charted(props)) != []


def test_the_catalog_has_the_chart():
    assert "Chart" in CATALOG.components


MAPS = yaml.safe_load((Path(__file__).parent / "maps.yaml").read_text())


def mapped(props: dict[str, Any]) -> App:
    return App(
        data={"places": [], "picked": None},
        components=[
            {"id": "root", "component": "Column", "children": ["map"]},
            {"id": "map", "component": "Map", **props},
        ],
        handlers={"pick": "def handle(state, event):\n    return state\n"},
    )


@pytest.mark.parametrize("props", MAPS["valid"])
async def test_an_app_takes_a_map(pool: AsyncMonty, props: dict[str, Any]):
    assert await validation_errors(pool, mapped(props)) == []


@pytest.mark.parametrize(
    ("props", "error"), [(c["props"], c["error"]) for c in MAPS["refused"]]
)
async def test_an_app_refuses_a_map_with_our_error(
    pool: AsyncMonty, props: dict[str, Any], error: str
):
    assert await validation_errors(pool, mapped(props)) == [f"component 'map': {error}"]


@pytest.mark.parametrize("props", MAPS["schema"])
async def test_an_app_refuses_a_map_of_the_wrong_shape(
    pool: AsyncMonty, props: dict[str, Any]
):
    assert await validation_errors(pool, mapped(props)) != []


def test_the_catalog_has_the_map():
    assert "Map" in CATALOG.components


@pytest.mark.parametrize("case", MAPS["markers"])
def test_an_item_is_a_marker_when_its_coordinates_are(case: dict[str, Any]):
    expected = [] if case["marker"] is None else [tuple(case["marker"][:3])]

    assert [(m.index, m.lat, m.lng) for m in markers([case["item"]])] == expected


def test_a_markers_index_counts_the_items_left_out():
    places = [{"lat": 1, "lng": 2}, {"lat": 100, "lng": 0}, "x", {"lat": 3, "lng": 4}]

    assert [(m.index, m.lat, m.lng) for m in markers(places)] == [(0, 1, 2), (3, 3, 4)]


def test_anything_but_a_list_has_no_markers():
    assert markers({"lat": 1, "lng": 2}) == []
    assert markers(None) == []


@pytest.mark.parametrize(("written", "number"), MAPS["coordinates"])
def test_a_coordinate_is_a_number_or_a_plain_decimal(written: Any, number: Any):
    assert coordinate(written) == number


@pytest.mark.parametrize(("value", "written"), MAPS["rounding"])
def test_a_click_is_rounded_to_six_decimals(value: float, written: float):
    lat, lng = clicked(value, value)

    assert (lat, lng) == (written, written)
    assert str(lat) != "-0.0"

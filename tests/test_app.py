from pathlib import Path
from typing import Any

import pytest
import yaml
from pydantic_monty import AsyncMonty

from haiku.love.app import App, validation_errors, without_validators

APPS = Path(__file__).parent / "apps"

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

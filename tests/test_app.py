from pathlib import Path

import yaml
from pydantic_monty import AsyncMonty

from haiku.love.app import App, validation_errors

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

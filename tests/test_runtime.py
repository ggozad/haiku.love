from pydantic_monty import AsyncMonty

from haiku.love.app import App, Grants
from haiku.love.host import Fixture, Host
from haiku.love.runtime import HandlerFailed, act, start


def app_with(source: str) -> App:
    return App(data={}, components=[], handlers={"go": source})


async def run(pool: AsyncMonty, source: str, host: Host | None = None):
    app = app_with(source)
    return await act(
        pool, app, {"count": 1}, "go", {"step": 2}, host or Host(Fixture(), app)
    )


async def test_act_returns_the_handlers_new_state(pool: AsyncMonty):
    source = (
        "def handle(state, event):\n"
        "    return {**state, 'count': state['count'] + event['step']}\n"
    )

    assert await run(pool, source) == {"count": 3}


async def test_act_leaves_the_given_state_alone(pool: AsyncMonty):
    state = {"count": 1}
    source = "def handle(state, event):\n    state['count'] = 9\n    return state\n"

    app = app_with(source)
    await act(pool, app, state, "go", {}, Host(Fixture(), app))

    assert state == {"count": 1}


async def test_act_reaches_granted_host_functions(pool: AsyncMonty):
    host = Host(
        Fixture(),
        App(data={}, components=[], handlers={}, grants=Grants(files=True)),
    )
    source = (
        "def handle(state, event):\n    write_file('a.txt', 'hi')\n    return state\n"
    )

    assert await run(pool, source, host) == {"count": 1}
    assert host.files == {"a.txt": "hi"}


async def test_an_unknown_action_fails(pool: AsyncMonty):
    app = app_with("")
    result = await act(pool, app, {}, "other", {}, Host(Fixture(), app))

    assert result == HandlerFailed(
        handler="other", kind="missing", message="no handler named 'other'"
    )


async def test_an_ungranted_host_function_fails(pool: AsyncMonty):
    source = "def handle(state, event):\n    return {'body': fetch('u')}\n"

    result = await run(pool, source)

    assert isinstance(result, HandlerFailed)
    assert result.kind == "raised"
    assert "NameError" in result.message


async def test_a_handler_that_raises_fails(pool: AsyncMonty):
    result = await run(pool, "def handle(state, event):\n    return 1 / 0\n")

    assert isinstance(result, HandlerFailed)
    assert result.kind == "raised"
    assert "ZeroDivisionError" in result.message


async def test_a_syntax_error_fails(pool: AsyncMonty):
    result = await run(pool, "def handle(state, event)\n    return state\n")

    assert isinstance(result, HandlerFailed)
    assert result.kind == "raised"
    assert "SyntaxError" in result.message


async def test_a_handler_that_runs_too_long_fails(pool: AsyncMonty):
    result = await run(
        pool, "def handle(state, event):\n    while True:\n        pass\n"
    )

    assert isinstance(result, HandlerFailed)
    assert "TimeoutError" in result.message


async def test_a_handler_that_allocates_too_much_fails(pool: AsyncMonty):
    source = "def handle(state, event):\n    x = [0] * 10**9\n    return state\n"

    result = await run(pool, source)

    assert isinstance(result, HandlerFailed)
    assert "MemoryError" in result.message


async def test_a_new_state_that_is_not_a_json_object_fails(pool: AsyncMonty):
    for value in [
        "[1]",
        "{1: 2}",
        "{'a': (1, 2)}",
        "{'a': {1, 2}}",
        "{'a': float('nan')}",
    ]:
        result = await run(pool, f"def handle(state, event):\n    return {value}\n")

        assert isinstance(result, HandlerFailed), value
        assert result.kind == "state", value


async def test_a_host_function_is_called_through_another_name(pool: AsyncMonty):
    app = App(
        data={},
        components=[],
        handlers={
            "go": "def handle(state, event):\n    read = read_file\n    return {'a': read('a.txt')}\n"
        },
        grants=Grants(files=True),
    )

    result = await act(
        pool, app, {}, "go", {}, Host(Fixture(files={"a.txt": "one"}), app)
    )

    assert result == {"a": "one"}


async def test_start_runs_the_hook_on_the_initial_data_with_an_empty_event(
    pool: AsyncMonty,
):
    app = App(
        data={"count": 1},
        components=[],
        handlers={},
        hooks={
            "start": "def handle(state, event):\n    return {**state, 'event': event}\n"
        },
    )

    assert await start(pool, app, Host(Fixture(), app)) == {"count": 1, "event": {}}


async def test_start_without_a_hook_gives_the_initial_data(pool: AsyncMonty):
    app = App(data={"count": 1}, components=[], handlers={})

    assert await start(pool, app, Host(Fixture(), app)) == {"count": 1}


async def test_a_start_hook_reads_the_apps_files(pool: AsyncMonty):
    app = App(
        data={},
        components=[],
        handlers={},
        grants=Grants(files=True),
        files={"log.txt": "one"},
        hooks={
            "start": "def handle(state, event):\n    return {'log': read_file('log.txt')}\n"
        },
    )

    assert await start(pool, app, Host(Fixture(), app)) == {"log": "one"}


async def test_a_start_hook_that_fails_names_the_hook(pool: AsyncMonty):
    app = App(
        data={},
        components=[],
        handlers={},
        hooks={"start": "def handle(state, event):\n    return 1\n"},
    )

    failed = await start(pool, app, Host(Fixture(), app))

    assert isinstance(failed, HandlerFailed)
    assert (failed.handler, failed.kind) == ("hooks.start", "state")


def files_host(files: dict[str, str] = {}, starting: dict[str, str] = {}) -> Host:
    return Host(
        Fixture(files=files),
        App(
            data={},
            components=[],
            handlers={},
            grants=Grants(files=True),
            files=starting,
        ),
    )


async def test_a_handler_reads_and_writes_its_files_with_pathlib(pool: AsyncMonty):
    host = files_host(starting={"in.txt": "a\nb\n"})
    source = (
        "from pathlib import Path\n"
        "def handle(state, event):\n"
        "    lines = Path('/files/in.txt').read_text().splitlines()\n"
        "    Path('/files/out.txt').write_text(str(len(lines)))\n"
        "    names = [p.name for p in Path('/files').iterdir()]\n"
        "    return {'names': names, 'there': Path('/files/out.txt').exists()}\n"
    )

    assert await run(pool, source, host) == {
        "names": ["in.txt", "out.txt"],
        "there": True,
    }
    assert host.files == {"out.txt": "2"}


async def test_a_handler_reads_and_writes_its_files_with_open(pool: AsyncMonty):
    host = files_host(files={"log.txt": "one\n"})
    source = (
        "def handle(state, event):\n"
        "    with open('/files/log.txt', 'a') as f:\n"
        "        f.write('two\\n')\n"
        "        f.write('three\\n')\n"
        "    with open('/files/log.txt') as f:\n"
        "        lines = [line.strip() for line in f]\n"
        "    with open('/files/copy.txt', 'w') as f:\n"
        "        f.write('|'.join(lines))\n"
        "    return {'lines': lines}\n"
    )

    assert await run(pool, source, host) == {"lines": ["one", "two", "three"]}
    assert host.files == {"log.txt": "one\ntwo\nthree\n", "copy.txt": "one|two|three"}


async def test_a_missing_file_raises_file_not_found_in_the_handler(pool: AsyncMonty):
    source = (
        "def handle(state, event):\n"
        "    try:\n"
        "        open('/files/none.txt').read()\n"
        "    except FileNotFoundError:\n"
        "        return {'missing': True}\n"
        "    return state\n"
    )

    assert await run(pool, source, files_host()) == {"missing": True}


async def test_a_file_outside_the_apps_directory_fails_the_handler(pool: AsyncMonty):
    host = files_host()
    source = (
        "def handle(state, event):\n    open('notes.txt').read()\n    return state\n"
    )

    result = await run(pool, source, host)

    assert isinstance(result, HandlerFailed)
    assert "PermissionError" in result.message
    assert host.refused == ["files: /notes.txt is not an app file"]


async def test_a_path_call_outside_the_contract_without_the_grant_is_recorded(
    pool: AsyncMonty,
):
    source = (
        "from pathlib import Path\n"
        "def handle(state, event):\n"
        "    try:\n"
        "        Path('/files/a.txt').read_bytes()\n"
        "    except PermissionError:\n"
        "        return {'refused': True}\n"
    )
    app = app_with(source)
    host = Host(Fixture(), app)

    assert await act(pool, app, {}, "go", {}, host) == {"refused": True}
    assert host.refused == ["files: not granted"]


async def test_file_access_without_the_grant_fails_the_handler(pool: AsyncMonty):
    source = (
        "from pathlib import Path\n"
        "def handle(state, event):\n"
        "    return {'x': Path('/files/a.txt').read_text()}\n"
    )
    app = app_with(source)
    host = Host(Fixture(files={"a.txt": "x"}), app)

    result = await act(pool, app, {}, "go", {}, host)

    assert isinstance(result, HandlerFailed)
    assert "PermissionError" in result.message
    assert host.refused == ["files: not granted"]

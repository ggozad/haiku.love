from pathlib import PurePosixPath
from typing import Any

import pytest
from pydantic_monty import NOT_HANDLED

from haiku.love.app import App, Grants
from haiku.love.host import Fixture, Host


def app(grants: Grants = Grants(), files: dict[str, str] = {}) -> App:
    return App(data={}, components=[], handlers={}, grants=grants, files=files)


def test_the_host_answers_every_host_name():
    host = Host(Fixture(), app())

    assert set(host.functions()) == {
        "read_file",
        "write_file",
        "list_files",
        "fetch",
        "complete",
    }


@pytest.mark.parametrize(
    ("name", "args"),
    [
        ("read_file", ("a.txt",)),
        ("write_file", ("a.txt", "x")),
        ("list_files", ()),
        ("fetch", ("https://a.example",)),
        ("complete", ("hi",)),
    ],
)
def test_an_ungranted_function_is_not_defined_and_recorded(
    name: str, args: tuple[str, ...]
):
    host = Host(Fixture(), app())

    with pytest.raises(NameError, match=f"name '{name}' is not defined"):
        host.functions()[name](*args)
    assert host.refused == [f"{name}: not granted"]


def test_files_start_from_the_fixture_and_take_writes():
    host = Host(Fixture(files={"a.txt": "one"}), app(Grants(files=True)))
    functions = host.functions()

    functions["write_file"]("b.txt", "two")

    assert functions["read_file"]("a.txt") == "one"
    assert host.files == {"a.txt": "one", "b.txt": "two"}


def test_the_host_copies_the_fixture_files():
    fixture = Fixture(files={"a.txt": "one"})

    Host(fixture, app(Grants(files=True))).functions()["write_file"]("a.txt", "two")

    assert fixture.files == {"a.txt": "one"}


def test_a_starting_file_is_read_until_a_file_of_its_name_is_written():
    host = Host(Fixture(), app(Grants(files=True), files={"a.txt": "start"}))
    functions = host.functions()

    assert functions["read_file"]("a.txt") == "start"
    assert host.files == {}
    functions["write_file"]("a.txt", "written")
    assert functions["read_file"]("a.txt") == "written"


def test_a_stored_file_comes_before_a_starting_one():
    host = Host(
        Fixture(files={"a.txt": "stored"}),
        app(Grants(files=True), files={"a.txt": "start"}),
    )

    assert host.functions()["read_file"]("a.txt") == "stored"


def test_list_files_names_the_written_and_starting_files_in_order():
    host = Host(
        Fixture(files={"b.txt": "stored"}),
        app(Grants(files=True), files={"c.txt": "start", "b.txt": "start"}),
    )
    functions = host.functions()

    functions["write_file"]("a.txt", "written")

    assert functions["list_files"]() == ["a.txt", "b.txt", "c.txt"]


def test_reading_a_missing_file_raises():
    host = Host(Fixture(), app(Grants(files=True)))

    with pytest.raises(FileNotFoundError, match="a.txt"):
        host.functions()["read_file"]("a.txt")


def test_fetch_answers_from_the_fixture():
    host = Host(
        Fixture(responses={"https://a.example/x": "body"}),
        app(Grants(fetch=["https://a.example"])),
    )

    assert host.functions()["fetch"]("https://a.example/x") == "body"
    with pytest.raises(ConnectionError, match="https://a.example/y"):
        host.functions()["fetch"]("https://a.example/y")
    assert host.refused == []


@pytest.mark.parametrize("url", ["https://b.example/x", "ftp://a.example/x"])
def test_fetch_from_an_undeclared_origin_is_refused_and_recorded(url: str):
    host = Host(
        Fixture(responses={url: "body"}), app(Grants(fetch=["https://a.example"]))
    )

    with pytest.raises(PermissionError, match="not an origin the app is granted"):
        host.functions()["fetch"](url)
    assert host.refused == [f"fetch {url}: not an origin the app is granted"]


def test_complete_answers_in_order_until_the_fixture_runs_out():
    host = Host(Fixture(completions=["first", "second"]), app(Grants(complete=True)))
    complete = host.functions()["complete"]

    assert [complete("a"), complete("b")] == ["first", "second"]
    with pytest.raises(RuntimeError, match="no completion left"):
        complete("c")


def test_complete_records_each_prompt():
    host = Host(Fixture(completions=["a", "b"]), app(Grants(complete=True)))

    host.functions()["complete"]("first")
    host.functions()["complete"]("second")

    assert host.prompts == ["first", "second"]


def call(host: Host, name: str, *args: str, **extra: Any) -> Any:
    """An OS call as Monty makes it, its path a PurePosixPath."""
    return host.os(
        name=name,
        args=(PurePosixPath(args[0]), *args[1:]),
        kwargs={},
        is_async=True,
        **extra,
    )


FILES = Grants(files=True)


def test_an_app_reads_its_files_written_and_starting():
    host = Host(Fixture(files={"a.txt": "written"}), app(FILES, {"b.txt": "start"}))

    assert call(host, "Path.read_text", "/files/a.txt") == "written"
    assert call(host, "Path.read_text", "/files/b.txt") == "start"


def test_reading_a_missing_app_file_raises_file_not_found():
    host = Host(Fixture(), app(FILES))

    with pytest.raises(FileNotFoundError, match="/files/a.txt"):
        call(host, "Path.read_text", "/files/a.txt")


def test_write_text_replaces_a_file_and_counts_code_points():
    host = Host(Fixture(files={"a.txt": "old"}), app(FILES))

    assert call(host, "Path.write_text", "/files/a.txt", "né😀") == 3
    assert host.files == {"a.txt": "né😀"}


def test_append_text_appends_to_a_starting_file_and_creates_a_missing_one():
    host = Host(Fixture(), app(FILES, {"log.txt": "one\n"}))

    assert call(host, "Path.append_text", "/files/log.txt", "two\n") == 4
    assert call(host, "Path.append_text", "/files/log.txt", "é") == 1
    assert call(host, "Path.append_text", "/files/new.txt", "x") == 1
    assert host.files == {"log.txt": "one\ntwo\né", "new.txt": "x"}


def test_iterdir_lists_the_starting_and_written_files_in_order():
    host = Host(Fixture(files={"c.txt": "", "a.txt": ""}), app(FILES, {"b.txt": ""}))

    assert call(host, "Path.iterdir", "/files") == [
        PurePosixPath("/files/a.txt"),
        PurePosixPath("/files/b.txt"),
        PurePosixPath("/files/c.txt"),
    ]


def test_iterdir_on_a_file_raises():
    host = Host(Fixture(files={"a.txt": ""}), app(FILES))

    with pytest.raises(NotADirectoryError, match="/files/a.txt"):
        call(host, "Path.iterdir", "/files/a.txt")


def test_exists_sees_the_directory_and_its_files():
    host = Host(Fixture(files={"a.txt": ""}), app(FILES, {"b.txt": ""}))

    assert call(host, "Path.exists", "/files") is True
    assert call(host, "Path.exists", "/files/a.txt") is True
    assert call(host, "Path.exists", "/files/b.txt") is True
    assert call(host, "Path.exists", "/files/c.txt") is False


def test_is_file_and_is_dir_tell_the_files_from_the_directory():
    host = Host(Fixture(files={"a.txt": ""}), app(FILES, {"b.txt": ""}))

    assert call(host, "Path.is_dir", "/files") is True
    assert call(host, "Path.is_file", "/files") is False
    assert call(host, "Path.is_file", "/files/a.txt") is True
    assert call(host, "Path.is_file", "/files/b.txt") is True
    assert call(host, "Path.is_file", "/files/c.txt") is False
    assert call(host, "Path.is_dir", "/files/a.txt") is False


def test_open_for_reading_needs_the_file():
    host = Host(Fixture(), app(FILES, {"a.txt": "x"}))

    handle = call(host, "open", "/files/a.txt", "r")

    assert (handle.path, handle.mode) == ("/files/a.txt", "r")
    with pytest.raises(FileNotFoundError, match="/files/b.txt"):
        call(host, "open", "/files/b.txt", "r")
    assert host.files == {}


def test_open_for_writing_empties_or_creates_the_file():
    host = Host(Fixture(files={"a.txt": "old"}), app(FILES))

    call(host, "open", "/files/a.txt", "w")
    call(host, "open", "/files/b.txt", "w")

    assert host.files == {"a.txt": "", "b.txt": ""}


def test_open_for_appending_keeps_the_file_or_creates_it_empty():
    host = Host(Fixture(files={"a.txt": "kept"}), app(FILES, {"s.txt": "start"}))

    handle = call(host, "open", "/files/a.txt", "a")
    call(host, "open", "/files/s.txt", "a")
    call(host, "open", "/files/new.txt", "a")

    assert handle.mode == "a"
    assert host.files == {"a.txt": "kept", "s.txt": "start", "new.txt": ""}


@pytest.mark.parametrize("mode", ["rb", "wb", "r+", "w+", "x"])
def test_open_refuses_a_mode_other_than_text_read_write_or_append(mode: str):
    host = Host(Fixture(files={"a.txt": "x"}), app(FILES))

    with pytest.raises(PermissionError, match="/files/a.txt"):
        call(host, "open", "/files/a.txt", mode)
    assert host.files == {"a.txt": "x"}


@pytest.mark.parametrize(
    ("name", "args"),
    [
        ("Path.read_text", ("/files/a.txt",)),
        ("Path.write_text", ("/files/a.txt", "x")),
        ("Path.append_text", ("/files/a.txt", "x")),
        ("Path.iterdir", ("/files",)),
        ("Path.exists", ("/files/a.txt",)),
        ("open", ("/files/a.txt", "r")),
    ],
)
def test_file_calls_without_the_files_grant_are_refused_and_recorded(
    name: str, args: tuple[str, ...]
):
    host = Host(Fixture(files={"a.txt": "x"}), app())

    with pytest.raises(PermissionError, match="Permission denied"):
        call(host, name, *args)
    assert host.refused == ["files: not granted"]


@pytest.mark.parametrize(
    "path",
    ["/notes.txt", "/files/sub/a.txt", "/files/.hidden", "/files/../a.txt", "/"],
)
def test_a_path_that_is_not_an_app_file_is_refused_and_recorded(path: str):
    host = Host(Fixture(), app(FILES))

    with pytest.raises(PermissionError, match="Permission denied"):
        call(host, "Path.read_text", path)
    assert host.refused == [f"files: {path} is not an app file"]


@pytest.mark.parametrize("name", ["Path.unlink", "Path.read_bytes"])
def test_other_path_calls_without_the_files_grant_are_refused_and_recorded(
    name: str,
):
    host = Host(Fixture(files={"a.txt": "x"}), app())

    with pytest.raises(PermissionError, match="Permission denied"):
        call(host, name, "/files/a.txt")
    assert host.refused == ["files: not granted"]


@pytest.mark.parametrize("name", ["Path.unlink", "Path.read_bytes", "os.getenv"])
def test_other_os_calls_are_left_to_monty(name: str):
    host = Host(Fixture(files={"a.txt": "x"}), app(FILES))

    assert call(host, name, "/files/a.txt") is NOT_HANDLED
    assert host.refused == []


def test_the_os_hook_takes_keywords_monty_may_add():
    host = Host(Fixture(files={"a.txt": "x"}), app(FILES))

    assert call(host, "Path.read_text", "/files/a.txt", later=True) == "x"

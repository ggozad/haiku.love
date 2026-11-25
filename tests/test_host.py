import pytest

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

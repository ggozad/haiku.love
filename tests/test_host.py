import pytest

from haiku.love.host import Fixture, Host


def test_host_offers_only_granted_functions():
    host = Host(Fixture(), grants=["read_file", "fetch"])

    assert set(host.functions()) == {"read_file", "fetch"}


def test_files_start_from_the_fixture_and_take_writes():
    host = Host(Fixture(files={"a.txt": "one"}), grants=["read_file", "write_file"])
    functions = host.functions()

    functions["write_file"]("b.txt", "two")

    assert functions["read_file"]("a.txt") == "one"
    assert host.files == {"a.txt": "one", "b.txt": "two"}


def test_host_copies_the_fixture_files():
    fixture = Fixture(files={"a.txt": "one"})

    Host(fixture, grants=["write_file"]).functions()["write_file"]("a.txt", "two")

    assert fixture.files == {"a.txt": "one"}


def test_reading_a_missing_file_raises():
    host = Host(Fixture(), grants=["read_file"])

    with pytest.raises(FileNotFoundError, match="a.txt"):
        host.functions()["read_file"]("a.txt")


def test_fetch_answers_from_the_fixture():
    host = Host(Fixture(responses={"https://a.example": "body"}), grants=["fetch"])

    assert host.functions()["fetch"]("https://a.example") == "body"
    with pytest.raises(ConnectionError, match="https://b.example"):
        host.functions()["fetch"]("https://b.example")


def test_complete_answers_in_order_until_the_fixture_runs_out():
    host = Host(Fixture(completions=["first", "second"]), grants=["complete"])
    complete = host.functions()["complete"]

    assert [complete("a"), complete("b")] == ["first", "second"]
    with pytest.raises(RuntimeError, match="no completion left"):
        complete("c")


def test_complete_records_each_prompt():
    host = Host(Fixture(completions=["a", "b"]), grants=["complete"])

    host.functions()["complete"]("first")
    host.functions()["complete"]("second")

    assert host.prompts == ["first", "second"]

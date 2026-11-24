import asyncio
import sqlite3
from collections.abc import AsyncGenerator, AsyncIterator, Iterator
from contextlib import asynccontextmanager, closing
from pathlib import Path
from typing import Any

import pytest
from starlette.applications import Starlette
from starlette.exceptions import HTTPException
from starlette.testclient import TestClient

from haiku.love.app import MAX_FILE_BYTES
from haiku.love.builder import EXAMPLE
from haiku.love.sessions import (
    DEFAULT_TITLE,
    MAX_FILES,
    Sessions,
    default_path,
    routes,
)


@pytest.fixture
async def sessions(tmp_path: Path) -> AsyncIterator[Sessions]:
    store = Sessions(tmp_path / "sessions.db")
    yield store
    await store.aclose()


@pytest.fixture
def served(tmp_path: Path) -> Iterator[tuple[TestClient, Sessions]]:
    """The session routes over a store, and the store, used on the client's loop."""
    store = Sessions(tmp_path / "sessions.db")

    @asynccontextmanager
    async def lifespan(app: Starlette) -> AsyncGenerator[None]:
        app.state.sessions = store
        yield
        await store.aclose()

    with TestClient(Starlette(routes=routes, lifespan=lifespan)) as client:
        yield client, store


@pytest.fixture
def client(served: tuple[TestClient, Sessions]) -> TestClient:
    return served[0]


def user(text: str, id: str = "u1") -> dict[str, Any]:
    return {"id": id, "role": "user", "content": text}


def assistant(text: str, id: str = "a1") -> dict[str, Any]:
    return {"id": id, "role": "assistant", "content": text}


async def test_a_new_session_is_empty(sessions: Sessions) -> None:
    created = await sessions.create()

    stored = await sessions.get(created["id"])

    assert stored["title"] == DEFAULT_TITLE
    assert (stored["messages"], stored["state"], stored["runs"]) == ([], {}, [])


async def test_a_committed_turn_is_stored(sessions: Sessions) -> None:
    session = (await sessions.create())["id"]

    await sessions.commit_turn(
        session, "r1", user("A todo list."), [assistant("Done.")], {"app": EXAMPLE}
    )

    stored = await sessions.get(session)
    assert stored["messages"] == [user("A todo list."), assistant("Done.")]
    assert stored["state"] == {"app": EXAMPLE}
    assert stored["runs"] == ["r1"]
    assert stored["title"] == "A todo list."


async def test_the_first_message_titles_the_session_and_later_ones_do_not(
    sessions: Sessions,
) -> None:
    session = (await sessions.create())["id"]
    long = "A todo list with " + "many words " * 10

    await sessions.commit_turn(session, "r1", user(long), [], {})
    await sessions.commit_turn(session, "r2", user("Something else", "u2"), [], {})

    title = (await sessions.get(session))["title"]
    assert len(title) == 60
    assert title.endswith("...")


async def test_only_the_first_turn_titles_the_session(sessions: Sessions) -> None:
    session = (await sessions.create())["id"]

    await sessions.commit_turn(session, "r1", user(DEFAULT_TITLE), [], {})
    await sessions.commit_turn(session, "r2", user("Something else", "u2"), [], {})

    assert (await sessions.get(session))["title"] == DEFAULT_TITLE


async def test_a_rename_survives_later_turns(sessions: Sessions) -> None:
    session = (await sessions.create())["id"]
    await sessions.commit_turn(session, "r1", user("A todo list."), [], {})

    await sessions.update(session, DEFAULT_TITLE)
    await sessions.commit_turn(session, "r2", user("Make it blue.", "u2"), [], {})

    assert (await sessions.get(session))["title"] == DEFAULT_TITLE


async def test_a_first_message_without_text_keeps_the_default_title(
    sessions: Sessions,
) -> None:
    session = (await sessions.create())["id"]
    image = [{"type": "image", "source": {"type": "url", "value": "x"}}]

    await sessions.commit_turn(session, "r1", {**user(""), "content": image}, [], {})

    assert (await sessions.get(session))["title"] == DEFAULT_TITLE


async def test_sessions_are_listed_most_recent_first(sessions: Sessions) -> None:
    first = (await sessions.create())["id"]
    second = (await sessions.create())["id"]
    await sessions.commit_turn(first, "r1", user("Later."), [], {})

    listed = [s["id"] for s in await sessions.summaries()]

    assert listed == [first, second]


async def test_a_session_is_renamed(sessions: Sessions) -> None:
    session = (await sessions.create())["id"]

    renamed = await sessions.update(session, "Groceries")

    assert renamed["title"] == "Groceries"


async def test_a_deleted_session_is_gone(sessions: Sessions) -> None:
    session = (await sessions.create())["id"]

    await sessions.delete(session)

    with pytest.raises(HTTPException) as raised:
        await sessions.get(session)
    assert raised.value.status_code == 404


async def test_a_held_session_refuses_a_second_holder(sessions: Sessions) -> None:
    session = (await sessions.create())["id"]
    sessions.admit(session, "r1")

    with pytest.raises(HTTPException) as raised:
        sessions.admit(session, "r2")

    assert raised.value.status_code == 409
    assert sessions.in_flight(session) == "r1"
    with pytest.raises(HTTPException):
        await sessions.update(session, "Renamed")


async def test_a_released_session_takes_a_new_holder(sessions: Sessions) -> None:
    session = (await sessions.create())["id"]
    sessions.admit(session, "r1")

    sessions.release(session, "r2")
    assert sessions.in_flight(session) == "r1"
    sessions.release(session, "r1")

    sessions.admit(session, "r2")
    assert sessions.in_flight(session) == "r2"


async def test_a_started_commit_holds_the_session_until_it_lands(
    sessions: Sessions,
) -> None:
    session = (await sessions.create())["id"]
    sessions.admit(session, "r1")
    landing = asyncio.Event()

    async def write() -> None:
        await landing.wait()

    commit = sessions.start_commit(session, "r1", write())
    sessions.abandon(session, "r1")
    assert sessions.in_flight(session) == "r1"

    landing.set()
    await commit
    assert sessions.in_flight(session) is None


async def test_an_abandoned_run_without_a_commit_releases_the_session(
    sessions: Sessions,
) -> None:
    session = (await sessions.create())["id"]
    sessions.admit(session, "r1")

    sessions.abandon(session, "r1")

    assert sessions.in_flight(session) is None


async def test_a_store_at_another_schema_version_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "sessions.db"
    with closing(sqlite3.connect(path)) as db:
        db.execute("PRAGMA user_version = 99")
    store = Sessions(path)

    with pytest.raises(HTTPException) as raised:
        await store.summaries()

    assert raised.value.status_code == 503
    assert "schema version 99" in str(raised.value.detail)


async def test_a_session_at_another_payload_version_is_refused(
    sessions: Sessions,
) -> None:
    session = (await sessions.create())["id"]
    db = await sessions.connection()
    await db.execute("UPDATE sessions SET data = ?", ('{"version": 99}',))
    await db.commit()

    with pytest.raises(HTTPException) as raised:
        await sessions.get(session)

    assert raised.value.status_code == 503


def test_the_routes_create_list_get_rename_and_delete(client: TestClient) -> None:
    created = client.post("/api/sessions")
    assert created.status_code == 201
    session = created.json()["id"]

    assert [s["id"] for s in client.get("/api/sessions").json()["sessions"]] == [
        session
    ]
    got = client.get(f"/api/sessions/{session}").json()
    assert got["in_flight_run_id"] is None
    assert got["runs"] == []
    renamed = client.patch(f"/api/sessions/{session}", json={"title": "Groceries"})
    assert renamed.json()["title"] == "Groceries"
    assert client.delete(f"/api/sessions/{session}").status_code == 204
    assert client.get(f"/api/sessions/{session}").status_code == 404


def test_a_session_read_during_a_release_still_names_the_run(
    served: tuple[TestClient, Sessions], monkeypatch: pytest.MonkeyPatch
) -> None:
    client, store = served
    session = client.post("/api/sessions").json()["id"]
    store.admit(session, "r1")
    read = store.get

    async def read_then_release(session_id: str) -> dict[str, Any]:
        stored = await read(session_id)
        store.release(session_id, "r1")
        return stored

    monkeypatch.setattr(store, "get", read_then_release)

    assert client.get(f"/api/sessions/{session}").json()["in_flight_run_id"] == "r1"


@pytest.mark.parametrize(
    "body", ["{}", '{"title": ""}', '{"title": 3}', "[]", "null", "42", "{title"]
)
def test_a_rename_needs_a_title(client: TestClient, body: str) -> None:
    session = client.post("/api/sessions").json()["id"]

    response = client.patch(
        f"/api/sessions/{session}",
        content=body,
        headers={"content-type": "application/json"},
    )

    assert response.status_code == 400


def test_the_app_route_serves_the_sessions_app(
    served: tuple[TestClient, Sessions],
) -> None:
    client, store = served
    session = client.post("/api/sessions").json()["id"]
    assert client.get(f"/api/sessions/{session}/app").status_code == 404
    portal = client.portal
    assert portal is not None

    portal.call(store.commit_turn, session, "r1", user("A todo."), [], {"app": EXAMPLE})

    response = client.get(f"/api/sessions/{session}/app")
    assert response.json() == EXAMPLE
    assert "attachment" in response.headers["content-disposition"]


def test_the_store_is_where_the_environment_says(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.delenv("HAIKU_LOVE_SESSIONS", raising=False)
    assert default_path() == Path("sessions.db")

    monkeypatch.setenv("HAIKU_LOVE_SESSIONS", str(tmp_path / "chat.db"))
    assert default_path() == tmp_path / "chat.db"


async def test_a_reopened_store_keeps_its_sessions(tmp_path: Path) -> None:
    first = Sessions(tmp_path / "sessions.db")
    session = (await first.create())["id"]
    await first.aclose()

    second = Sessions(tmp_path / "sessions.db")
    try:
        assert (await second.get(session))["id"] == session
    finally:
        await second.aclose()


def press(id: str, action: str = "add", **context: Any) -> dict[str, Any]:
    return {"id": id, "action": action, "context": context}


async def test_live_data_and_presses_are_stored_per_app(sessions: Sessions) -> None:
    session = (await sessions.create())["id"]

    await sessions.write_live(session, "a1", {"count": 1}, [press("p1", n=1)])
    await sessions.write_live(session, "a1", {"count": 2}, [press("p2", n=2)])
    await sessions.write_live(session, "a2", {"other": True}, [])

    live = await sessions.live(session, "a1")
    assert live["data"] == {"count": 2}
    assert [(p["action"], p["context"]) for p in live["presses"]] == [
        ("add", {"n": 1}),
        ("add", {"n": 2}),
    ]
    assert live["presses"][0]["seq"] < live["presses"][1]["seq"]
    assert (await sessions.live(session, "a2"))["data"] == {"other": True}
    assert await sessions.live(session, "a3") == {"data": None, "presses": []}


async def test_a_write_without_data_keeps_the_stored_data(sessions: Sessions) -> None:
    session = (await sessions.create())["id"]
    await sessions.write_live(session, "a1", {"count": 1}, [])

    await sessions.write_live(session, "a1", None, [press("p1")])

    live = await sessions.live(session, "a1")
    assert live["data"] == {"count": 1}
    assert len(live["presses"]) == 1


async def test_a_retried_press_is_stored_once(sessions: Sessions) -> None:
    session = (await sessions.create())["id"]

    await sessions.write_live(session, "a1", {}, [press("p1")])
    await sessions.write_live(session, "a1", {}, [press("p1"), press("p2")])

    assert len((await sessions.live(session, "a1"))["presses"]) == 2


async def test_live_writes_go_through_while_a_run_holds_the_session(
    sessions: Sessions,
) -> None:
    session = (await sessions.create())["id"]
    sessions.admit(session, "r1")

    await sessions.write_live(session, "a1", {"count": 3}, [])

    assert (await sessions.live(session, "a1"))["data"] == {"count": 3}


async def test_a_live_write_to_an_unknown_session_is_refused(
    sessions: Sessions,
) -> None:
    with pytest.raises(HTTPException) as raised:
        await sessions.write_live("missing", "a1", {}, [])

    assert raised.value.status_code == 404


async def test_a_commit_drops_the_presses_its_run_saw_and_other_apps_live_data(
    sessions: Sessions,
) -> None:
    session = (await sessions.create())["id"]
    await sessions.write_live(session, "a1", {"count": 1}, [press("p1")])
    await sessions.write_live(session, "a2", {"other": True}, [press("p2")])
    seen = (await sessions.live(session, "a1"))["presses"][0]["seq"]
    await sessions.write_live(session, "a1", {"count": 2}, [press("p3")])

    await sessions.commit_turn(
        session, "r1", user("Hi."), [], {"app": EXAMPLE, "app_id": "a1"}, seen
    )

    live = await sessions.live(session, "a1")
    assert live["data"] == {"count": 2}
    assert [p["context"] for p in live["presses"]] == [{}]
    assert len(live["presses"]) == 1
    assert await sessions.live(session, "a2") == {"data": None, "presses": []}


async def test_a_commit_without_an_app_drops_all_live_data(
    sessions: Sessions,
) -> None:
    session = (await sessions.create())["id"]
    await sessions.write_live(session, "a1", {"count": 1}, [press("p1")])

    await sessions.commit_turn(session, "r1", user("Hi."), [], {})

    assert await sessions.live(session, "a1") == {"data": None, "presses": []}


async def test_a_live_write_and_a_commit_at_once_both_land(
    sessions: Sessions,
) -> None:
    session = (await sessions.create())["id"]

    await asyncio.gather(
        sessions.commit_turn(
            session, "r1", user("Hi."), [], {"app": EXAMPLE, "app_id": "a1"}
        ),
        sessions.write_live(session, "a1", {"count": 5}, [press("p1")]),
    )

    assert (await sessions.get(session))["runs"] == ["r1"]
    live = await sessions.live(session, "a1")
    assert live["data"] == {"count": 5}
    assert len(live["presses"]) == 1


async def test_a_deleted_session_takes_its_live_data(sessions: Sessions) -> None:
    session = (await sessions.create())["id"]
    await sessions.write_live(session, "a1", {"count": 1}, [press("p1")])

    await sessions.delete(session)

    assert await sessions.live(session, "a1") == {"data": None, "presses": []}


def test_the_live_route_stores_data_and_the_session_shows_its_apps(
    served: tuple[TestClient, Sessions],
) -> None:
    client, store = served
    session = client.post("/api/sessions").json()["id"]
    portal = client.portal
    assert portal is not None
    portal.call(
        store.commit_turn,
        session,
        "r1",
        user("A todo list."),
        [],
        {"app": EXAMPLE, "app_id": "a1"},
    )

    written = client.put(
        f"/api/sessions/{session}/live/a1",
        json={"data": {"draft": "x", "items": []}, "presses": [press("p1")]},
    )

    assert written.status_code == 204
    assert client.get(f"/api/sessions/{session}").json()["live_data"] == {
        "draft": "x",
        "items": [],
    }


def test_a_session_without_live_data_shows_none(client: TestClient) -> None:
    session = client.post("/api/sessions").json()["id"]

    assert client.get(f"/api/sessions/{session}").json()["live_data"] is None


@pytest.mark.parametrize(
    "body",
    [
        "not json",
        "[]",
        '{"data": []}',
        '{"presses": {}}',
        '{"presses": [{"id": 1, "action": "add", "context": {}}]}',
        '{"presses": [{"id": "p", "action": 2, "context": {}}]}',
        '{"presses": [{"id": "p", "action": "add", "context": []}]}',
        '{"presses": ["p"]}',
    ],
)
def test_a_live_write_needs_data_or_presses_in_shape(
    client: TestClient, body: str
) -> None:
    session = client.post("/api/sessions").json()["id"]

    response = client.put(f"/api/sessions/{session}/live/a1", content=body)

    assert response.status_code == 400


FILES_APP = {**EXAMPLE, "grants": {"files": True}}


def filed(app: dict[str, Any] = FILES_APP, app_id: str = "a1", files_id: str = "f1"):
    return {"app": app, "app_id": app_id, "files_id": files_id}


async def test_files_are_stored_per_set(sessions: Sessions) -> None:
    session = (await sessions.create())["id"]

    await sessions.write_file(session, "f1", "a.txt", "one")
    await sessions.write_file(session, "f1", "a.txt", "two")
    await sessions.write_file(session, "f2", "b.txt", "other")

    assert await sessions.read_file(session, "f1", "a.txt") == "two"
    assert await sessions.read_file(session, "f1", "b.txt") is None
    assert await sessions.files(session, "f1") == {"a.txt": "two"}


async def test_a_set_holds_at_most_its_number_of_files(sessions: Sessions) -> None:
    session = (await sessions.create())["id"]
    for n in range(MAX_FILES):
        await sessions.write_file(session, "f1", f"{n}.txt", "x")

    await sessions.write_file(session, "f1", "0.txt", "rewritten")
    with pytest.raises(HTTPException) as raised:
        await sessions.write_file(session, "f1", "more.txt", "x")

    assert raised.value.status_code == 413
    assert await sessions.read_file(session, "f1", "0.txt") == "rewritten"


async def test_concurrent_writes_keep_to_the_cap(sessions: Sessions) -> None:
    session = (await sessions.create())["id"]
    for n in range(MAX_FILES - 1):
        await sessions.write_file(session, "f1", f"{n}.txt", "x")

    results = await asyncio.gather(
        sessions.write_file(session, "f1", "a.txt", "x"),
        sessions.write_file(session, "f1", "b.txt", "x"),
        return_exceptions=True,
    )

    assert len(await sessions.files(session, "f1")) == MAX_FILES
    assert sum(isinstance(r, HTTPException) for r in results) == 1


async def test_a_turn_without_its_state_yet_shows_the_stored_one(
    sessions: Sessions,
) -> None:
    session = (await sessions.create())["id"]
    await sessions.commit_turn(session, "r0", user("Hi."), [], filed())

    sessions.admit(session, "r1", lambda: {})

    assert await sessions.shown(session) == filed()


async def test_a_commit_drops_every_set_but_its_states(sessions: Sessions) -> None:
    session = (await sessions.create())["id"]
    await sessions.write_file(session, "f1", "a.txt", "old")
    await sessions.write_file(session, "f2", "a.txt", "new")

    await sessions.commit_turn(session, "r1", user("Hi."), [], filed(files_id="f2"))

    assert await sessions.files(session, "f1") == {}
    assert await sessions.files(session, "f2") == {"a.txt": "new"}


async def test_a_deleted_session_takes_its_files(sessions: Sessions) -> None:
    session = (await sessions.create())["id"]
    await sessions.write_file(session, "f1", "a.txt", "one")

    await sessions.delete(session)

    assert await sessions.files(session, "f1") == {}


async def test_the_shown_state_is_the_running_turns_then_the_stored_one(
    sessions: Sessions,
) -> None:
    session = (await sessions.create())["id"]
    await sessions.commit_turn(session, "r0", user("Hi."), [], filed())
    running = filed(app_id="a2", files_id="f2")

    sessions.admit(session, "r1", lambda: running)
    assert await sessions.shown(session) == running
    sessions.release(session, "r1")

    assert await sessions.shown(session) == filed()


def stored(served: tuple[TestClient, Sessions], state: dict[str, Any]) -> str:
    client, store = served
    session = client.post("/api/sessions").json()["id"]
    portal = client.portal
    assert portal is not None
    portal.call(store.commit_turn, session, "r0", user("Hi."), [], state)
    return session


def test_the_file_routes_write_read_and_list_the_apps_files(
    served: tuple[TestClient, Sessions],
) -> None:
    client, _ = served
    session = stored(served, filed())
    base = f"/api/sessions/{session}/files"

    assert client.get(f"{base}/a.txt?app=a1").status_code == 404
    assert client.put(f"{base}/a.txt?app=a1", content="héllo").status_code == 204

    read = client.get(f"{base}/a.txt?app=a1")
    assert (read.status_code, read.text) == (200, "héllo")
    assert read.headers["content-type"].startswith("text/plain")
    assert client.get(f"{base}?app=a1").json() == {"files": {"a.txt": "héllo"}}


@pytest.mark.parametrize(
    "method, path", [("GET", "/a.txt"), ("PUT", "/a.txt"), ("GET", "")]
)
def test_a_file_call_for_another_app_is_refused(
    served: tuple[TestClient, Sessions], method: str, path: str
) -> None:
    client, _ = served
    session = stored(served, filed())

    response = client.request(
        method, f"/api/sessions/{session}/files{path}?app=old", content="x"
    )

    assert response.status_code == 409


def test_a_file_call_for_an_app_without_the_files_grant_is_refused(
    served: tuple[TestClient, Sessions],
) -> None:
    client, _ = served
    session = stored(served, filed(app=EXAMPLE))

    response = client.put(f"/api/sessions/{session}/files/a.txt?app=a1", content="x")

    assert response.status_code == 403


def test_a_file_call_on_a_session_without_an_app_is_refused(
    served: tuple[TestClient, Sessions],
) -> None:
    client, _ = served
    session = client.post("/api/sessions").json()["id"]

    response = client.get(f"/api/sessions/{session}/files/a.txt?app=")

    assert response.status_code == 409


@pytest.mark.parametrize("name", ["-a.txt", ".hidden", "a b"])
def test_a_file_that_is_not_plainly_named_is_refused(
    served: tuple[TestClient, Sessions], name: str
) -> None:
    client, _ = served
    session = stored(served, filed())

    response = client.put(f"/api/sessions/{session}/files/{name}?app=a1", content="x")

    assert response.status_code == 400


def test_a_file_over_the_size_limit_is_refused(
    served: tuple[TestClient, Sessions],
) -> None:
    client, _ = served
    session = stored(served, filed())

    response = client.put(
        f"/api/sessions/{session}/files/a.txt?app=a1",
        content="x" * (MAX_FILE_BYTES + 1),
    )

    assert response.status_code == 413


def test_a_file_that_is_not_utf8_is_refused(
    served: tuple[TestClient, Sessions],
) -> None:
    client, _ = served
    session = stored(served, filed())

    response = client.put(
        f"/api/sessions/{session}/files/a.txt?app=a1", content=b"\xff\xfe"
    )

    assert response.status_code == 400


def test_a_file_call_during_a_turn_goes_to_the_turns_app(
    served: tuple[TestClient, Sessions],
) -> None:
    client, store = served
    session = stored(served, filed())
    store.admit(session, "r1", lambda: filed(app_id="a2", files_id="f2"))

    assert (
        client.put(
            f"/api/sessions/{session}/files/a.txt?app=a1", content="x"
        ).status_code
        == 409
    )
    assert (
        client.put(
            f"/api/sessions/{session}/files/a.txt?app=a2", content="x"
        ).status_code
        == 204
    )
    store.release(session, "r1")

    assert client.get(f"/api/sessions/{session}/files/a.txt?app=a2").status_code == 409
    assert client.get(f"/api/sessions/{session}/files/a.txt?app=a1").status_code == 404

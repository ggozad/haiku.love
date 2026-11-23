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

from haiku.love.builder import EXAMPLE
from haiku.love.sessions import DEFAULT_TITLE, Sessions, default_path, routes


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

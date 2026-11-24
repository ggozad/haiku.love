import asyncio
import json
import os
import uuid
import weakref
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import aiosqlite
from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import JSONResponse, PlainTextResponse, Response
from starlette.routing import Route

from haiku.love.app import FILE_NAME, MAX_FILE_BYTES, Grants

SCHEMA_VERSION = 3
PAYLOAD_VERSION = 1
DEFAULT_TITLE = "New session"
TITLE_LENGTH = 60
# The most files one set holds.
MAX_FILES = 64


def default_path() -> Path:
    return Path(os.environ.get("HAIKU_LOVE_SESSIONS", "sessions.db"))


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _empty() -> dict[str, Any]:
    return {"version": PAYLOAD_VERSION, "messages": [], "state": {}, "runs": []}


def _text(content: Any) -> str:
    return content if isinstance(content, str) else ""


class Sessions:
    """Chat sessions in one SQLite file, one row per session.

    A session's `data` holds its AG-UI messages, its state (the app) and the
    ids of its committed runs. The `live` and `presses` tables hold each app's
    data in the user's preview and their presses on it, written apart from
    the turns, and `files` the app's files, by the state's `files_id`. The
    server runs as one worker, so the in-flight table here is the only record
    of which run holds a session.
    """

    def __init__(self, path: Path) -> None:
        self.path = path
        self._db: aiosqlite.Connection | None = None
        self._opening = asyncio.Lock()
        # Who holds each session: a run id, or a change's own token.
        self._in_flight: dict[str, str] = {}
        # The state of the run holding each session, as the run changes it.
        self._running: dict[str, Callable[[], dict[str, Any]]] = {}
        # Runs whose commit has started and not landed: their hold outlives the request.
        self._committing: set[tuple[str, str]] = set()

    async def connection(self) -> aiosqlite.Connection:
        async with self._opening:
            if self._db is None:
                self._db = await self._open()
        return self._db

    async def _open(self) -> aiosqlite.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        db = await aiosqlite.connect(self.path)
        db.row_factory = aiosqlite.Row
        rows = await db.execute_fetchall("PRAGMA user_version")
        version = next(iter(rows))[0]
        if version == 0:
            await db.execute(
                "CREATE TABLE IF NOT EXISTS sessions ("
                "id TEXT PRIMARY KEY, title TEXT NOT NULL, "
                "created_at TEXT NOT NULL, updated_at TEXT NOT NULL, "
                "data TEXT NOT NULL)"
            )
            await db.execute(
                "CREATE TABLE IF NOT EXISTS live ("
                "session_id TEXT NOT NULL, app TEXT NOT NULL, data TEXT NOT NULL, "
                "PRIMARY KEY (session_id, app))"
            )
            await db.execute(
                "CREATE TABLE IF NOT EXISTS presses ("
                "seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT NOT NULL UNIQUE, "
                "session_id TEXT NOT NULL, app TEXT NOT NULL, "
                "action TEXT NOT NULL, context TEXT NOT NULL)"
            )
            await db.execute(
                "CREATE TABLE IF NOT EXISTS files ("
                "session_id TEXT NOT NULL, files_id TEXT NOT NULL, "
                "name TEXT NOT NULL, content TEXT NOT NULL, "
                "PRIMARY KEY (session_id, files_id, name))"
            )
            await db.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
            await db.commit()
        elif version != SCHEMA_VERSION:
            await db.close()
            raise HTTPException(
                503,
                f"the session store {self.path} is at schema version {version}, "
                f"and this server reads version {SCHEMA_VERSION}",
            )
        return db

    async def aclose(self) -> None:
        if self._db is not None:
            await self._db.close()
            self._db = None

    def in_flight(self, session_id: str) -> str | None:
        return self._in_flight.get(session_id)

    def admit(
        self,
        session_id: str,
        holder: str,
        state: Callable[[], dict[str, Any]] | None = None,
    ) -> None:
        """Hold the session for one run or one change, refusing any other. A run gives its `state`.

        Synchronous, so no other request can pass the check between it and the hold.
        """
        if session_id in self._in_flight:
            raise HTTPException(409, "a run is in flight on this session")
        self._in_flight[session_id] = holder
        if state is not None:
            self._running[session_id] = state

    def release(self, session_id: str, holder: str) -> None:
        if self._in_flight.get(session_id) == holder:
            del self._in_flight[session_id]
            self._running.pop(session_id, None)

    async def shown(self, session_id: str) -> dict[str, Any]:
        """The state the session shows: the running turn's once it has one, else the stored one."""
        running = self._running.get(session_id)
        state = running() if running else None
        return state or (await self.get(session_id))["state"]

    def abandon(self, session_id: str, run_id: str) -> None:
        """Release a run that will not commit. A run whose commit has started keeps its hold."""
        if (session_id, run_id) not in self._committing:
            self.release(session_id, run_id)

    def tie(self, session_id: str, run_id: str, guard: object) -> None:
        """Abandon the run when `guard` is collected, which covers a response whose body never streamed."""
        weakref.finalize(guard, self.abandon, session_id, run_id)

    def committing(self, session_id: str, run_id: str) -> bool:
        return (session_id, run_id) in self._committing

    def start_commit(
        self, session_id: str, run_id: str, write: Awaitable[None]
    ) -> asyncio.Future[None]:
        """Run a turn's commit as its own task, holding the session until it lands."""
        self._committing.add((session_id, run_id))
        task = asyncio.ensure_future(write)

        def landed(_: asyncio.Future[None]) -> None:
            self._committing.discard((session_id, run_id))
            self.release(session_id, run_id)

        task.add_done_callback(landed)
        return task

    async def summaries(self) -> list[dict[str, Any]]:
        db = await self.connection()
        rows = await (
            await db.execute(
                "SELECT id, title, created_at, updated_at FROM sessions "
                "ORDER BY updated_at DESC"
            )
        ).fetchall()
        return [dict(row) for row in rows]

    async def create(self) -> dict[str, Any]:
        db = await self.connection()
        now = _now()
        session = {
            "id": str(uuid.uuid4()),
            "title": DEFAULT_TITLE,
            "created_at": now,
            "updated_at": now,
        }
        await db.execute(
            "INSERT INTO sessions (id, title, created_at, updated_at, data) "
            "VALUES (?, ?, ?, ?, ?)",
            (*session.values(), json.dumps(_empty())),
        )
        await db.commit()
        return session

    async def get(self, session_id: str) -> dict[str, Any]:
        db = await self.connection()
        row = await (
            await db.execute("SELECT * FROM sessions WHERE id = ?", (session_id,))
        ).fetchone()
        if row is None:
            raise HTTPException(404, f"no session {session_id!r}")
        data = json.loads(row["data"])
        if data.get("version") != PAYLOAD_VERSION:
            raise HTTPException(
                503,
                f"session {session_id!r} is stored at version {data.get('version')}, "
                f"and this server reads version {PAYLOAD_VERSION}",
            )
        return {
            "id": row["id"],
            "title": row["title"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            **data,
        }

    async def _write(self, session: dict[str, Any]) -> None:
        db = await self.connection()
        data = {key: session[key] for key in _empty()}
        await db.execute(
            "UPDATE sessions SET title = ?, updated_at = ?, data = ? WHERE id = ?",
            (session["title"], _now(), json.dumps(data), session["id"]),
        )
        await db.commit()

    async def update(self, session_id: str, title: str) -> dict[str, Any]:
        token = f"change-{uuid.uuid4()}"
        self.admit(session_id, token)
        try:
            session = await self.get(session_id)
            session["title"] = title
            await self._write(session)
            return await self.get(session_id)
        finally:
            self.release(session_id, token)

    async def delete(self, session_id: str) -> None:
        token = f"change-{uuid.uuid4()}"
        self.admit(session_id, token)
        try:
            await self.get(session_id)
            db = await self.connection()
            await db.execute("DELETE FROM sessions WHERE id = ?", (session_id,))
            await db.execute("DELETE FROM live WHERE session_id = ?", (session_id,))
            await db.execute("DELETE FROM presses WHERE session_id = ?", (session_id,))
            await db.execute("DELETE FROM files WHERE session_id = ?", (session_id,))
            await db.commit()
        finally:
            self.release(session_id, token)

    async def commit_turn(
        self,
        session_id: str,
        run_id: str,
        user_message: dict[str, Any],
        new_messages: list[dict[str, Any]],
        state: dict[str, Any],
        seen: int = 0,
    ) -> None:
        """Store one finished turn: the user's message, the run's messages and the state it left.

        The live data of other apps goes, and so do the presses up to `seen`,
        the ones the run showed the agent, and every set of files but the state's.
        """
        session = await self.get(session_id)
        first = not session["runs"]
        session["messages"].extend([user_message, *new_messages])
        session["state"] = state
        session["runs"].append(run_id)
        if first and session["title"] == DEFAULT_TITLE:
            text = _text(user_message.get("content")).strip()
            if text:
                cut = TITLE_LENGTH - 3
                session["title"] = (
                    text if len(text) <= TITLE_LENGTH else f"{text[:cut]}..."
                )
        await self._write(session)
        db = await self.connection()
        app = state.get("app_id", "")
        await db.execute(
            "DELETE FROM live WHERE session_id = ? AND app != ?", (session_id, app)
        )
        await db.execute(
            "DELETE FROM presses WHERE session_id = ? AND (app != ? OR seq <= ?)",
            (session_id, app, seen),
        )
        await db.execute(
            "DELETE FROM files WHERE session_id = ? AND files_id != ?",
            (session_id, state.get("files_id", "")),
        )
        await db.commit()

    async def read_file(self, session_id: str, files_id: str, name: str) -> str | None:
        db = await self.connection()
        row = await (
            await db.execute(
                "SELECT content FROM files WHERE session_id = ? AND files_id = ? AND name = ?",
                (session_id, files_id, name),
            )
        ).fetchone()
        return None if row is None else row["content"]

    async def write_file(
        self, session_id: str, files_id: str, name: str, content: str
    ) -> None:
        """Write a file of the set, refusing a new one past MAX_FILES."""
        db = await self.connection()
        # One statement, so a write between the count and the insert cannot pass the cap.
        written = await db.execute(
            "INSERT OR REPLACE INTO files (session_id, files_id, name, content) "
            "SELECT ?, ?, ?, ? WHERE (SELECT COUNT(*) FROM files "
            "WHERE session_id = ? AND files_id = ? AND name != ?) < ?",
            (
                session_id,
                files_id,
                name,
                content,
                session_id,
                files_id,
                name,
                MAX_FILES,
            ),
        )
        await db.commit()
        if written.rowcount == 0:
            raise HTTPException(413, f"an app keeps at most {MAX_FILES} files")

    async def files(self, session_id: str, files_id: str) -> dict[str, str]:
        """The set's files, by name."""
        db = await self.connection()
        rows = await db.execute_fetchall(
            "SELECT name, content FROM files WHERE session_id = ? AND files_id = ? "
            "ORDER BY name",
            (session_id, files_id),
        )
        return {row["name"]: row["content"] for row in rows}

    async def write_live(
        self,
        session_id: str,
        app: str,
        data: dict[str, Any] | None,
        presses: list[dict[str, Any]],
    ) -> None:
        """Set an app's live data, when given, and add the user's presses, each id once."""
        await self.get(session_id)
        db = await self.connection()
        if data is not None:
            await db.execute(
                "INSERT OR REPLACE INTO live (session_id, app, data) VALUES (?, ?, ?)",
                (session_id, app, json.dumps(data)),
            )
        await db.executemany(
            "INSERT OR IGNORE INTO presses (id, session_id, app, action, context) "
            "VALUES (?, ?, ?, ?, ?)",
            [
                (p["id"], session_id, app, p["action"], json.dumps(p["context"]))
                for p in presses
            ],
        )
        await db.commit()

    async def live(self, session_id: str, app: str) -> dict[str, Any]:
        """An app's live data, or None, and the user's presses on it in order."""
        db = await self.connection()
        row = await (
            await db.execute(
                "SELECT data FROM live WHERE session_id = ? AND app = ?",
                (session_id, app),
            )
        ).fetchone()
        rows = await db.execute_fetchall(
            "SELECT seq, action, context FROM presses "
            "WHERE session_id = ? AND app = ? ORDER BY seq",
            (session_id, app),
        )
        return {
            "data": None if row is None else json.loads(row["data"]),
            "presses": [
                {
                    "seq": r["seq"],
                    "action": r["action"],
                    "context": json.loads(r["context"]),
                }
                for r in rows
            ],
        }


def _sessions(request: Request) -> Sessions:
    return request.app.state.sessions


async def list_sessions(request: Request) -> JSONResponse:
    return JSONResponse({"sessions": await _sessions(request).summaries()})


async def create_session(request: Request) -> JSONResponse:
    return JSONResponse(await _sessions(request).create(), status_code=201)


async def get_session(request: Request) -> JSONResponse:
    sessions = _sessions(request)
    session_id = request.path_params["session_id"]
    # A run commits before it releases, so a hold read first never hides a stored turn.
    in_flight = sessions.in_flight(session_id)
    session = await sessions.get(session_id)
    live = await sessions.live(session_id, session["state"].get("app_id", ""))
    return JSONResponse(
        {**session, "in_flight_run_id": in_flight, "live_data": live["data"]}
    )


async def update_session(request: Request) -> JSONResponse:
    try:
        body = await request.json()
    except ValueError:
        body = None
    title = body.get("title") if isinstance(body, dict) else None
    if not (isinstance(title, str) and title.strip()):
        raise HTTPException(400, "title must be a non-empty string")
    session = await _sessions(request).update(request.path_params["session_id"], title)
    return JSONResponse(session)


async def delete_session(request: Request) -> Response:
    await _sessions(request).delete(request.path_params["session_id"])
    return Response(status_code=204)


def _press(value: Any) -> bool:
    return (
        isinstance(value, dict)
        and isinstance(value.get("id"), str)
        and isinstance(value.get("action"), str)
        and isinstance(value.get("context"), dict)
    )


async def write_live(request: Request) -> Response:
    try:
        body = await request.json()
    except ValueError:
        body = None
    if not isinstance(body, dict):
        raise HTTPException(400, "the body must be an object")
    data = body.get("data")
    presses = body.get("presses", [])
    if data is not None and not isinstance(data, dict):
        raise HTTPException(400, "data must be an object")
    if not (isinstance(presses, list) and all(_press(p) for p in presses)):
        raise HTTPException(
            400, "presses must be a list of {id, action, context} objects"
        )
    await _sessions(request).write_live(
        request.path_params["session_id"], request.path_params["app"], data, presses
    )
    return Response(status_code=204)


async def session_app(request: Request) -> JSONResponse:
    """The session's app as JSON, to keep or open elsewhere."""
    session = await _sessions(request).get(request.path_params["session_id"])
    app = session["state"].get("app")
    if app is None:
        raise HTTPException(404, "the session has no app yet")
    return JSONResponse(
        app, headers={"content-disposition": 'attachment; filename="app.json"'}
    )


async def _files_id(request: Request) -> str:
    """The files of the app the session shows, when the request names that app and it is granted files."""
    session_id = request.path_params["session_id"]
    state = await _sessions(request).shown(session_id)
    if "app" not in state or request.query_params.get("app") != state.get("app_id"):
        raise HTTPException(409, "the session shows another app")
    if not Grants.model_validate(state["app"].get("grants", {})).files:
        raise HTTPException(403, "the app is not granted files")
    return state["files_id"]


def _file_name(request: Request) -> str:
    name = request.path_params["name"]
    if not FILE_NAME.fullmatch(name):
        raise HTTPException(400, f"'{name}' is not a plain file name")
    return name


async def read_file(request: Request) -> Response:
    session_id = request.path_params["session_id"]
    files_id = await _files_id(request)
    content = await _sessions(request).read_file(
        session_id, files_id, _file_name(request)
    )
    if content is None:
        raise HTTPException(404, "no such file")
    return PlainTextResponse(content)


async def write_file(request: Request) -> Response:
    session_id = request.path_params["session_id"]
    files_id = await _files_id(request)
    name = _file_name(request)
    body = await request.body()
    if len(body) > MAX_FILE_BYTES:
        raise HTTPException(413, f"a file is at most {MAX_FILE_BYTES} bytes")
    try:
        content = body.decode()
    except UnicodeDecodeError as error:
        raise HTTPException(400, "a file is UTF-8 text") from error
    await _sessions(request).write_file(session_id, files_id, name, content)
    return Response(status_code=204)


async def list_files(request: Request) -> JSONResponse:
    session_id = request.path_params["session_id"]
    files_id = await _files_id(request)
    return JSONResponse({"files": await _sessions(request).files(session_id, files_id)})


routes = [
    Route("/api/sessions", list_sessions, methods=["GET"]),
    Route("/api/sessions", create_session, methods=["POST"]),
    Route("/api/sessions/{session_id}", get_session, methods=["GET"]),
    Route("/api/sessions/{session_id}", update_session, methods=["PATCH"]),
    Route("/api/sessions/{session_id}", delete_session, methods=["DELETE"]),
    Route("/api/sessions/{session_id}/app", session_app, methods=["GET"]),
    Route("/api/sessions/{session_id}/live/{app}", write_live, methods=["PUT"]),
    Route("/api/sessions/{session_id}/files", list_files, methods=["GET"]),
    Route("/api/sessions/{session_id}/files/{name}", read_file, methods=["GET"]),
    Route("/api/sessions/{session_id}/files/{name}", write_file, methods=["PUT"]),
]

import argparse
import asyncio
import os
from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import Any, Literal

import uvicorn
from ag_ui.core import BaseEvent, Message, RunAgentInput, StateSnapshotEvent
from pydantic import TypeAdapter, ValidationError
from pydantic_ai import Agent, AgentRunResult, UnexpectedModelBehavior
from pydantic_ai.exceptions import ModelAPIError
from pydantic_ai.models import Model
from pydantic_ai.ui.ag_ui import AGUIAdapter
from pydantic_monty import AsyncMonty
from starlette.applications import Starlette
from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import (
    JSONResponse,
    PlainTextResponse,
    Response,
    StreamingResponse,
)
from starlette.routing import Route

from haiku.love.app import Grants
from haiku.love.builder import builder, chat_model
from haiku.love.chat import Answer, ChatDeps, Commands, chat_agent
from haiku.love.config import load_config
from haiku.love.network import Failed, Refused, Resolver, fetch_text, resolve
from haiku.love.sessions import Sessions, default_path
from haiku.love.sessions import routes as session_routes
from haiku.love.telemetry import configure_logfire

MESSAGES = TypeAdapter(list[Message])


def dumped(message: Message) -> dict[str, Any]:
    return message.model_dump(mode="json", by_alias=True, exclude_none=True)


KEEPALIVE = ": keepalive\n\n"
# The most characters of a reply that `complete` gives an app.
MAX_REPLY = 64 * 1024


def failure(status: int, error: str, detail: str) -> JSONResponse:
    """A host call's failure: the Python exception the handler sees, and why."""
    return JSONResponse({"error": error, "detail": detail}, status_code=status)


async def host_call(
    request: Request, argument: str
) -> tuple[Grants, str] | JSONResponse:
    """The grants of the app the session shows and the call's argument, or why the call is refused."""
    try:
        body = await request.json()
    except ValueError:
        body = None
    if not (
        isinstance(body, dict)
        and isinstance(body.get("app_id"), str)
        and isinstance(body.get(argument), str)
    ):
        return failure(400, "TypeError", f"the body is {{app_id, {argument}}}")
    state = await request.app.state.sessions.shown(request.path_params["session_id"])
    if "app" not in state or body["app_id"] != state.get("app_id"):
        return failure(409, "OSError", "the session shows another app")
    return Grants.model_validate(state["app"].get("grants", {})), body[argument]


async def with_keepalive(
    chunks: AsyncIterator[str], every: float
) -> AsyncGenerator[str]:
    """The chunks, with an SSE comment whenever `every` seconds pass without one."""
    source = aiter(chunks)
    pending = asyncio.ensure_future(anext(source))
    try:
        while True:
            done, _ = await asyncio.wait({pending}, timeout=every)
            if not done:
                yield KEEPALIVE
                continue
            try:
                chunk = pending.result()
            except StopAsyncIteration:
                return
            yield chunk
            pending = asyncio.ensure_future(anext(source))
    finally:
        pending.cancel()
        with suppress(BaseException):
            await pending
        if isinstance(
            source, AsyncGenerator
        ):  # pragma: no branch - encode_stream is a generator
            await source.aclose()


async def turn_events(
    adapter: AGUIAdapter[ChatDeps, str],
    deps: ChatDeps,
    sessions: Sessions,
    session_id: str,
    run_id: str,
    user_message: dict[str, Any],
) -> AsyncGenerator[BaseEvent]:
    """The run's events, with the turn committed once the run completes.

    The commit is the durable boundary: it runs before the state snapshot and
    `RUN_FINISHED` go out, and it is shielded, so a client leaving during or
    after it does not undo a completed turn. A run that does not complete
    stores nothing. The session is held until the commit lands.
    """
    commit: asyncio.Future[None] | None = None
    seen = max((p["seq"] for p in deps.live["presses"]), default=0)

    async def on_complete(result: AgentRunResult[str]) -> AsyncIterator[BaseEvent]:
        nonlocal commit
        messages = [dumped(m) for m in AGUIAdapter.dump_messages(result.new_messages())]
        commit = sessions.start_commit(
            session_id,
            run_id,
            sessions.commit_turn(
                session_id, run_id, user_message, messages, deps.state, seen
            ),
        )
        await asyncio.shield(commit)
        yield StateSnapshotEvent(snapshot=deps.state)

    try:
        async for event in adapter.run_stream(deps=deps, on_complete=on_complete):
            yield event
    finally:
        if commit is None:
            sessions.abandon(session_id, run_id)


async def start_turn(
    sessions: Sessions,
    agent: Agent[ChatDeps, str],
    deps: ChatDeps,
    run_input: RunAgentInput,
    accept: str | None,
) -> tuple[AGUIAdapter[ChatDeps, str], AsyncGenerator[BaseEvent]]:
    """Hold the session and prepare a run on it: one new user message, the rest and the live data from the store.

    While the run holds the session, the store shows its state, so host calls authorize against the run's app.
    """
    session_id, run_id = run_input.thread_id, run_input.run_id
    sessions.admit(session_id, run_id, lambda: deps.state)
    deps.files = lambda files_id: sessions.files(session_id, files_id)
    try:
        session = await sessions.get(session_id)
        deps.live = await sessions.live(session_id, session["state"].get("app_id", ""))
        stored = {message["id"] for message in session["messages"]}
        new = [m for m in run_input.messages if m.id not in stored]
        if (
            len(new) != 1
            or new[0] is not run_input.messages[-1]
            or new[0].role != "user"
        ):
            raise HTTPException(400, "the input must end in one new user message")
        if run_id in session["runs"]:
            raise HTTPException(400, f"run {run_id!r} is already stored")
        authoritative = run_input.model_copy(
            update={
                "messages": [*MESSAGES.validate_python(session["messages"]), new[0]],
                "state": session["state"],
                "tools": [],
                "context": [],
                "forwarded_props": {},
            }
        )
        adapter = AGUIAdapter(agent=agent, run_input=authoritative, accept=accept)
        events = turn_events(
            adapter, deps, sessions, session_id, run_id, dumped(new[0])
        )
        sessions.tie(session_id, run_id, events)
    except BaseException:
        sessions.release(session_id, run_id)
        raise
    return adapter, events


def create_app(
    chat: Model,
    build: Model,
    output: Literal["tool", "native", "express"],
    sessions: Path,
    retries: int = 3,
    keepalive: float = 15.0,
    *,
    complete: Model | None = None,
    fetch_allow: list[str] = [],
    resolve: Resolver = resolve,
    fetch_timeout: float = 9.0,
    complete_timeout: float = 55.0,
) -> Starlette:
    """The chat over AG-UI at `POST /v1/chat/stream`, the browser's answers to use_app, its apps' fetch and complete, and the session routes over the store at `sessions`.

    An app's `complete` asks the `complete` model, the chat's when none is
    given. Its `fetch` reaches hosts at addresses that are not public only
    when `fetch_allow` names them.
    """
    talker = chat_agent(chat)
    maker = builder(build, retries, output)
    completer = Agent(complete or chat)
    holder: dict[str, Any] = {}
    commands = Commands()

    @asynccontextmanager
    async def lifespan(app: Starlette) -> AsyncGenerator[None]:
        app.state.sessions = Sessions(sessions)
        async with (
            AsyncMonty() as pool,
            talker,
            maker,
            completer,
        ):
            holder["pool"] = pool
            yield
        await app.state.sessions.aclose()

    async def stream(request: Request) -> Response:
        try:
            run_input = AGUIAdapter.build_run_input(await request.body())
        except ValidationError as error:
            return PlainTextResponse(str(error), status_code=422)
        accept = request.headers.get("accept")
        deps = ChatDeps(
            pool=holder["pool"],
            builder=maker,
            output=output,
            session_id=run_input.thread_id,
            commands=commands,
        )
        adapter, events = await start_turn(
            request.app.state.sessions, talker, deps, run_input, accept
        )
        return StreamingResponse(
            with_keepalive(adapter.encode_stream(events), keepalive),
            media_type=adapter.build_event_stream().content_type,
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    async def answer(request: Request) -> Response:
        try:
            answered = Answer.model_validate_json(await request.body())
        except ValidationError as error:
            return PlainTextResponse(str(error), status_code=422)
        params = request.path_params
        if not commands.answer(params["session_id"], params["command"], answered):
            raise HTTPException(404, "no use_app command waits for that answer")
        return Response(status_code=204)

    async def fetch(request: Request) -> Response:
        called = await host_call(request, "url")
        if isinstance(called, JSONResponse):
            return called
        grants, url = called
        if not grants.fetch:
            return failure(403, "PermissionError", "the app is not granted fetch")
        try:
            body = await fetch_text(
                url,
                grants.fetch,
                fetch_allow,
                resolve=resolve,
                timeout=fetch_timeout,
            )
        except Refused as error:
            return failure(403, "PermissionError", str(error))
        except Failed as error:
            return failure(502, "ConnectionError", str(error))
        except TimeoutError:
            return failure(
                504, "TimeoutError", f"{url} took longer than {fetch_timeout} s"
            )
        return JSONResponse({"body": body})

    async def ask(request: Request) -> Response:
        called = await host_call(request, "prompt")
        if isinstance(called, JSONResponse):
            return called
        grants, prompt = called
        if not grants.complete:
            return failure(403, "PermissionError", "the app is not granted complete")
        try:
            async with asyncio.timeout(complete_timeout):
                result = await completer.run(prompt)
        except TimeoutError:
            return failure(
                504, "TimeoutError", f"the model took longer than {complete_timeout} s"
            )
        except (ModelAPIError, UnexpectedModelBehavior) as error:
            return failure(502, "ConnectionError", f"the model failed: {error}")
        return JSONResponse({"reply": result.output[:MAX_REPLY]})

    return Starlette(
        routes=[
            Route("/v1/chat/stream", stream, methods=["POST"]),
            Route("/api/sessions/{session_id}/fetch", fetch, methods=["POST"]),
            Route("/api/sessions/{session_id}/complete", ask, methods=["POST"]),
            Route(
                "/api/sessions/{session_id}/steps/{command}", answer, methods=["POST"]
            ),
            *session_routes,
        ],
        lifespan=lifespan,
    )


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m haiku.love.server")
    parser.add_argument("--model", default=os.environ.get("HAIKU_LOVE_MODEL", "qwen"))
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args(argv)
    loaded = load_config()
    models = loaded.models
    if args.model not in models:
        parser.error(
            f"unknown model '{args.model}', expected one of: {', '.join(models)}"
        )
    config = models[args.model]  # pragma: no cover - starts a server
    configure_logfire()  # pragma: no cover
    model = chat_model(config)  # pragma: no cover
    complete = (  # pragma: no cover
        chat_model(models[loaded.app_model]) if loaded.app_model else None
    )
    uvicorn.run(  # pragma: no cover
        create_app(
            model,
            model,
            config.output,
            default_path(),
            complete=complete,
            fetch_allow=loaded.fetch_allow,
        ),
        host=args.host,
        port=args.port,
    )


if __name__ == "__main__":  # pragma: no cover
    main()

import argparse
import os
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

import uvicorn
from ag_ui.core import UserMessage
from pydantic import ValidationError
from pydantic_ai.models import Model
from pydantic_ai.ui.ag_ui import AGUIAdapter
from pydantic_monty import AsyncMonty
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import PlainTextResponse, Response
from starlette.routing import Route

from haiku.love.builder import builder, chat_model
from haiku.love.chat import ChatDeps, chat_agent
from haiku.love.config import load_config
from haiku.love.sessions import Sessions, default_path
from haiku.love.sessions import routes as session_routes
from haiku.love.telemetry import configure_logfire


def create_app(
    chat: Model,
    build: Model,
    output: Literal["tool", "native", "express"],
    sessions: Path,
    retries: int = 3,
) -> Starlette:
    """`POST /agent`: AG-UI runs of the chat agent, which builds apps with the builder. The session routes over the store at `sessions`."""
    talker = chat_agent(chat)
    maker = builder(build, retries, output)
    holder: dict[str, AsyncMonty] = {}

    @asynccontextmanager
    async def lifespan(app: Starlette) -> AsyncGenerator[None]:
        app.state.sessions = Sessions(sessions)
        async with AsyncMonty() as pool, talker, maker:
            holder["pool"] = pool
            yield
        await app.state.sessions.aclose()

    async def run(request: Request) -> Response:
        try:
            run_input = AGUIAdapter.build_run_input(await request.body())
        except ValidationError as error:
            return PlainTextResponse(str(error), status_code=422)
        if not run_input.messages or not isinstance(
            run_input.messages[-1], UserMessage
        ):
            return PlainTextResponse("A run ends in a user message.", status_code=400)
        # The client's tools and context stay out of the run, and the state starts empty.
        trusted = run_input.model_copy(update={"state": {}, "tools": [], "context": []})
        adapter = AGUIAdapter(
            agent=talker, run_input=trusted, accept=request.headers.get("accept")
        )
        deps = ChatDeps(pool=holder["pool"], builder=maker)
        return adapter.streaming_response(adapter.run_stream(deps=deps))

    return Starlette(
        routes=[Route("/agent", run, methods=["POST"]), *session_routes],
        lifespan=lifespan,
    )


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m haiku.love.server")
    parser.add_argument("--model", default=os.environ.get("HAIKU_LOVE_MODEL", "qwen"))
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args(argv)
    models = load_config().models
    if args.model not in models:
        parser.error(
            f"unknown model '{args.model}', expected one of: {', '.join(models)}"
        )
    config = models[args.model]  # pragma: no cover - starts a server
    configure_logfire()  # pragma: no cover
    model = chat_model(config)  # pragma: no cover
    uvicorn.run(  # pragma: no cover
        create_app(model, model, config.output, default_path()),
        host=args.host,
        port=args.port,
    )


if __name__ == "__main__":  # pragma: no cover
    main()

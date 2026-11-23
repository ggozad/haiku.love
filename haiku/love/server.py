import argparse
import os
from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import asynccontextmanager
from typing import Literal

import uvicorn
from ag_ui.core import (
    BaseEvent,
    StateSnapshotEvent,
    UserMessage,
)
from pydantic import ValidationError
from pydantic_ai import AgentRunResult, ModelRetry, UnexpectedModelBehavior
from pydantic_ai.exceptions import ToolRetryError
from pydantic_ai.models import Model
from pydantic_ai.ui.ag_ui import AGUIAdapter, AGUIEventStream
from pydantic_monty import AsyncMonty
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import PlainTextResponse, Response
from starlette.routing import Route

from haiku.love.app import App
from haiku.love.builder import builder, chat_model, prompt, retry_text
from haiku.love.config import load_config
from haiku.love.telemetry import configure_logfire


def rejection(error: Exception) -> str | None:
    """The final rejection's text, when the builder ran out of retries."""
    if not isinstance(error, UnexpectedModelBehavior):
        return None
    cause = error.__cause__
    if isinstance(cause, ModelRetry):
        return cause.message
    if isinstance(cause, ToolRetryError):
        return retry_text(cause.tool_retry)
    if isinstance(cause, ValidationError):
        return str(cause)
    return None


class BuildEvents(AGUIEventStream[AsyncMonty, App]):
    """AG-UI events whose `RUN_ERROR` names why the last app was rejected."""

    async def on_error(self, error: Exception) -> AsyncIterator[BaseEvent]:
        message = rejection(error)
        # The stock handler reports the error's text.
        reported = error if message is None else Exception(message)
        async for event in super().on_error(reported):
            yield event


class BuildAdapter(AGUIAdapter[AsyncMonty, App]):
    def build_event_stream(self) -> BuildEvents:
        return BuildEvents(
            self.run_input,
            accept=self.accept,
            ag_ui_version=self.ag_ui_version,
            include_usage=self.include_usage,
            manage_system_prompt=self.manage_system_prompt,
            preserve_file_data=self.preserve_file_data,
        )


async def snapshot(result: AgentRunResult[App]) -> AsyncIterator[BaseEvent]:
    yield StateSnapshotEvent(snapshot={"app": result.output.model_dump()})


def create_app(
    model: Model,
    output: Literal["tool", "native", "express"],
    retries: int = 3,
) -> Starlette:
    """`POST /agent`: AG-UI runs that build an app from the latest user message."""
    agent = builder(model, retries, output)
    holder: dict[str, AsyncMonty] = {}

    @asynccontextmanager
    async def lifespan(_: Starlette) -> AsyncGenerator[None]:
        async with AsyncMonty() as pool, agent:
            holder["pool"] = pool
            yield

    async def run(request: Request) -> Response:
        try:
            run_input = BuildAdapter.build_run_input(await request.body())
        except ValidationError as error:
            return PlainTextResponse(str(error), status_code=422)
        latest = next(
            (m for m in reversed(run_input.messages) if isinstance(m, UserMessage)),
            None,
        )
        if latest is None or not isinstance(latest.content, str):
            return PlainTextResponse("A run needs a user message.", status_code=400)
        # Only the latest request reaches the model. The client's state and tools stay out of the run.
        only_latest = run_input.model_copy(
            update={
                "messages": [
                    UserMessage(id=latest.id, content=prompt(latest.content, []))
                ],
                "state": {},
                "tools": [],
            }
        )
        adapter = BuildAdapter(
            agent=agent, run_input=only_latest, accept=request.headers.get("accept")
        )
        return adapter.streaming_response(
            adapter.run_stream(deps=holder["pool"], on_complete=snapshot)
        )

    return Starlette(routes=[Route("/agent", run, methods=["POST"])], lifespan=lifespan)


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
    uvicorn.run(
        create_app(chat_model(config), config.output), host=args.host, port=args.port
    )  # pragma: no cover


if __name__ == "__main__":  # pragma: no cover
    main()

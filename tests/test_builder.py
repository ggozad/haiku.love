import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from typing import Any

import pytest
import yaml
from pydantic_ai import (
    ModelMessage,
    ModelResponse,
    TextPart,
    ToolCallPart,
    ToolReturnPart,
    UnexpectedModelBehavior,
    UserPromptPart,
)
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.models.openai import OpenAIChatModel
from pydantic_monty import AsyncMonty

from haiku.love.app import App, Grants, catalog_guidelines, validation_errors
from haiku.love.builder import (
    ANY_ORIGIN,
    EXAMPLE,
    EXPRESS_INSTRUCTIONS,
    INSTRUCTIONS,
    build,
    builder,
    chat_model,
    prompt,
)
from haiku.love.chat import ChatDeps, chat_agent
from haiku.love.config import ModelConfig, load_config

ROOT = Path(__file__).parent.parent
APPS = ROOT / "tests" / "apps"
COUNTER = yaml.safe_load((APPS / "counter.yaml").read_text())["app"]
BROKEN = {**COUNTER, "handlers": {}}


def answering(*apps: dict[str, Any]) -> tuple[FunctionModel, list[list[ModelMessage]]]:
    """A model that answers each request with the next app, and the requests it saw."""
    seen: list[list[ModelMessage]] = []

    def respond(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        seen.append(messages)
        app = apps[min(len(seen), len(apps)) - 1]
        return ModelResponse(parts=[ToolCallPart(info.output_tools[0].name, app)])

    return FunctionModel(respond), seen


def test_chat_model_reaches_the_configured_server():
    model = chat_model(
        ModelConfig(
            model="gemma4:e4b-mlx",
            base_url="http://localhost:11434/v1",
            temperature=0.2,
            max_tokens=4096,
            extra_body={"reasoning_effort": "none"},
        )
    )

    assert isinstance(model, OpenAIChatModel)
    assert model.model_name == "gemma4:e4b-mlx"
    assert model.base_url == "http://localhost:11434/v1/"
    assert model.settings == {
        "temperature": 0.2,
        "max_tokens": 4096,
        "extra_body": {"reasoning_effort": "none"},
    }


def test_chat_model_never_sends_a_key_from_the_environment(
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-from-the-environment")

    model = chat_model(ModelConfig(model="m", base_url="http://localhost:1/v1"))

    assert model.client.api_key != "sk-from-the-environment"


async def test_chat_model_sends_the_chat_one_system_message(
    pool: AsyncMonty, allow_model_requests: None
) -> None:
    sent: list[dict[str, Any]] = []

    class Server(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            sent.append(
                json.loads(self.rfile.read(int(self.headers["content-length"])))
            )
            chunk = {
                "id": "c",
                "object": "chat.completion.chunk",
                "created": 0,
                "model": "m",
                "choices": [
                    {
                        "index": 0,
                        "finish_reason": "stop",
                        "delta": {"role": "assistant", "content": "Hello."},
                    }
                ],
            }
            body = f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n".encode()
            self.send_response(200)
            self.send_header("content-type", "text/event-stream")
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: Any) -> None:
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Server) as server:
        Thread(target=server.serve_forever, daemon=True).start()
        port = server.server_address[1]
        model = chat_model(
            ModelConfig(model="m", base_url=f"http://127.0.0.1:{port}/v1")
        )
        async with chat_agent(model) as agent:
            await agent.run(
                "A counter.", deps=ChatDeps(pool=pool, builder=builder(model))
            )
        server.shutdown()

    [request] = sent
    roles = [message["role"] for message in request["messages"]]
    assert roles == ["system", "user"]
    assert "There is no app yet." in request["messages"][0]["content"]


async def test_chat_model_keeps_one_leading_system_message_through_retries(
    pool: AsyncMonty, allow_model_requests: None
) -> None:
    sent: list[dict[str, Any]] = []

    class Server(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            sent.append(
                json.loads(self.rfile.read(int(self.headers["content-length"])))
            )
            reply = {
                "id": "c",
                "object": "chat.completion",
                "created": 0,
                "model": "m",
                "choices": [
                    {
                        "index": 0,
                        "finish_reason": "stop",
                        "message": {"role": "assistant", "content": "No app."},
                    }
                ],
            }
            body = json.dumps(reply).encode()
            self.send_response(200)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: Any) -> None:
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Server) as server:
        Thread(target=server.serve_forever, daemon=True).start()
        port = server.server_address[1]
        model = chat_model(
            ModelConfig(model="m", base_url=f"http://127.0.0.1:{port}/v1")
        )
        async with builder(model, retries=1, output="express") as agent:
            with pytest.raises(UnexpectedModelBehavior):
                await agent.run("A counter.", deps=pool)
        server.shutdown()

    assert len(sent) == 2
    for request in sent:
        roles = [message["role"] for message in request["messages"]]
        assert roles.count("system") == 1
        assert roles[0] == "system"


def test_chat_model_without_settings_has_none():
    model = chat_model(ModelConfig(model="m", base_url="http://localhost:1/v1"))

    assert model.settings is None


async def test_build_returns_the_models_app(pool: AsyncMonty):
    model, seen = answering(COUNTER)

    app = await build(builder(model), pool, "A counter", grants=Grants())

    assert app == App.model_validate(COUNTER)
    assert len(seen) == 1


async def test_the_prompt_carries_the_description_and_what_may_be_granted(
    pool: AsyncMonty,
):
    model, seen = answering(COUNTER)

    await build(
        builder(model),
        pool,
        "A notes app",
        grants=Grants(files=True, fetch=["https://a.example", "https://b.example"]),
    )

    [prompt] = [
        part.content for part in seen[0][0].parts if isinstance(part, UserPromptPart)
    ]
    assert isinstance(prompt, str)
    assert "A notes app" in prompt
    assert "in the directory /files" in prompt
    assert "from pathlib import Path" in prompt
    assert 'Path("/files/notes.txt").read_text()' in prompt
    assert 'open("/files/log.txt", "a")' in prompt
    assert '[p.name for p in Path("/files").iterdir()]' in prompt
    assert "read_file" not in prompt
    assert "A FileUpload lets the user give the app a text file" in prompt
    assert 'reads "/files/" + that name' in prompt
    assert '"files": true' in prompt
    assert "fetch(url: str) -> str" in prompt
    assert "https://a.example, https://b.example" in prompt
    assert "complete" not in prompt


def test_the_prompt_offers_fetch_from_any_origin():
    asked = prompt("A weather app", Grants(fetch=[ANY_ORIGIN]))

    assert "for a GET from any http or https origin" in asked
    assert "*" not in asked


async def test_the_prompt_says_when_no_function_is_granted(pool: AsyncMonty):
    model, seen = answering(COUNTER)

    await build(builder(model), pool, "A counter", grants=Grants())

    [prompt] = [
        part.content for part in seen[0][0].parts if isinstance(part, UserPromptPart)
    ]
    assert "Nothing is available, so the app has no grants." in str(prompt)


async def test_an_invalid_app_is_sent_back_with_its_errors(pool: AsyncMonty):
    model, seen = answering(BROKEN, COUNTER)

    app = await build(builder(model), pool, "A counter", grants=Grants())

    assert app == App.model_validate(COUNTER)
    retries = [
        part
        for part in seen[1][-1].parts
        if isinstance(part, ToolReturnPart) and part.outcome == "retried"
    ]
    assert "action 'increment' has no handler" in str(retries[0].content)


async def test_build_gives_up_after_the_retries(pool: AsyncMonty):
    model, seen = answering(BROKEN)

    with pytest.raises(UnexpectedModelBehavior):
        await build(builder(model, retries=2), pool, "A counter", grants=Grants())

    assert len(seen) == 3


@pytest.mark.vcr()
async def test_qwen_builds_a_valid_counter(
    pool: AsyncMonty, allow_model_requests: None
):
    qwen = chat_model(load_config(ROOT / "haiku.love.yaml").models["qwen"])

    async with builder(qwen) as agent:
        app = await build(
            agent,
            pool,
            "A counter with buttons to add and subtract one.",
            grants=Grants(),
        )

    assert await validation_errors(pool, app) == []
    assert app.handlers


def recording_mode(app: dict[str, Any]) -> tuple[FunctionModel, list[str]]:
    modes: list[str] = []

    def respond(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        modes.append(info.model_request_parameters.output_mode)
        if info.output_tools:
            return ModelResponse(parts=[ToolCallPart(info.output_tools[0].name, app)])
        return ModelResponse(parts=[TextPart(json.dumps(app))])

    return FunctionModel(respond), modes


async def test_builder_asks_for_tool_output_by_default(pool: AsyncMonty):
    model, modes = recording_mode(COUNTER)

    await build(builder(model), pool, "A counter", grants=Grants())

    assert modes == ["tool"]


async def test_builder_asks_for_native_output_when_told(pool: AsyncMonty):
    model, modes = recording_mode(COUNTER)

    app = await build(
        builder(model, output="native"), pool, "A counter", grants=Grants()
    )

    assert app == App.model_validate(COUNTER)
    assert modes == ["native"]


def test_the_prompt_drops_the_catalogs_message_format_examples():
    assert "createSurface" not in INSTRUCTIONS
    assert "Strict Hierarchy" in INSTRUCTIONS
    assert '"components": {"Text"' in INSTRUCTIONS


def test_both_prompts_say_a_chart_draws_its_bound_list():
    for instructions in (INSTRUCTIONS, EXPRESS_INSTRUCTIONS):
        assert "A Chart draws the list its data is bound to" in instructions


def test_both_prompts_say_how_a_maps_clicks_reach_a_handler():
    for instructions in (INSTRUCTIONS, EXPRESS_INSTRUCTIONS):
        assert "A Map draws a marker for each place" in instructions
        assert '"index" in event["at"]' in instructions


def test_both_prompts_say_a_modal_shows_its_trigger_in_its_own_place():
    for instructions in (INSTRUCTIONS, EXPRESS_INSTRUCTIONS):
        assert "A Modal shows its trigger where the Modal is placed" in instructions


def test_both_prompts_say_how_an_app_declares_grants_and_starting_files():
    assert "`grants`" in INSTRUCTIONS
    assert "`files`" in INSTRUCTIONS
    assert "<grants>" in EXPRESS_INSTRUCTIONS
    assert "<files>" in EXPRESS_INSTRUCTIONS


def test_both_prompts_name_the_importable_modules_and_how_to_read_a_csv():
    for instructions in (INSTRUCTIONS, EXPRESS_INSTRUCTIONS):
        assert "json, math, re, datetime, collections, itertools, csv and pathlib" in (
            instructions
        )
        assert "csv.DictReader(text.splitlines())" in instructions


def test_the_prompts_example_is_the_todo_app():
    todo = yaml.safe_load((APPS / "todo.yaml").read_text())["app"]

    assert EXAMPLE == todo
    assert json.dumps(EXAMPLE) in INSTRUCTIONS


def test_catalog_instructions_without_examples_stay_whole():
    assert catalog_guidelines("Use Row.") == "Use Row."
    assert catalog_guidelines("Use Row.\n\n## Examples\nExample 1") == "Use Row."

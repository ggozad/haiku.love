import json
from typing import Any, Literal

from a2ui.inference_formats.express.prompt_generator import ExpressPromptGenerator
from pydantic import ValidationError
from pydantic_ai import (
    Agent,
    ModelRetry,
    NativeOutput,
    RunContext,
    TextOutput,
    UnexpectedModelBehavior,
)
from pydantic_ai.exceptions import ToolRetryError
from pydantic_ai.messages import RetryFeedbackPart, ToolReturnPart
from pydantic_ai.models import Model
from pydantic_ai.models.openai import OpenAIChatModel, OpenAIChatModelSettings
from pydantic_ai.profiles.openai import OpenAIModelProfile
from pydantic_ai.providers.openai import OpenAIProvider
from pydantic_monty import AsyncMonty

from haiku.love.app import CATALOG, PROTOCOL_VERSION, App, Grants, validation_errors
from haiku.love.config import ModelConfig
from haiku.love.express import parse_express, to_reply
from haiku.love.host import HostFunction

# In the grants a builder is offered: fetch from any origin.
ANY_ORIGIN = "*"

SIGNATURES: dict[HostFunction, str] = {
    "fetch": "fetch(url: str) -> str: the response body",
    "complete": "complete(prompt: str) -> str: a language model's reply",
}

# The todo app of tests/apps/todo.yaml, an example of the App's shape.
EXAMPLE = {
    "data": {"draft": "", "items": []},
    "components": [
        {"id": "root", "component": "Column", "children": ["draft", "add", "items"]},
        {
            "id": "draft",
            "component": "TextField",
            "label": "New item",
            "value": {"@path": "/draft"},
        },
        {"id": "add_label", "component": "Text", "text": "Add"},
        {
            "id": "add",
            "component": "Button",
            "child": "add_label",
            "action": {
                "event": {"name": "add", "context": {"text": {"@path": "/draft"}}}
            },
        },
        {
            "id": "items",
            "component": "List",
            "children": {"path": "/items", "componentId": "item"},
        },
        {"id": "item", "component": "Row", "children": ["item_done", "item_text"]},
        {
            "id": "item_done",
            "component": "CheckBox",
            "label": "Done",
            "value": {"@path": "done"},
        },
        {"id": "item_text", "component": "Text", "text": {"@path": "text"}},
    ],
    "handlers": {
        "add": 'def handle(state, event):\n    item = {"text": event["text"], "done": False}\n    return {**state, "draft": "", "items": state["items"] + [item]}\n'
    },
}


def catalog_for_prompt() -> str:
    return json.dumps(CATALOG.to_json())


COMPONENTS = """\
- Each component is placed in one parent. A Modal shows its trigger where the Modal is placed: put the Modal where its button goes, and never list the trigger anywhere else.
- A Chart draws the list its data is bound to, so a handler that appends to the list adds a point. Bind `data` to the list's path, name the key of each point's x value in `x`, or a pie slice's label, and the keys of the values drawn in `y`.
- A Map draws a marker for each place in the list its data is bound to, a place being an object with `lat`, `lng` and an optional `label`. To take clicks, give it `value`, the path a click writes, and `action`: a click on the map writes `{"lat": ..., "lng": ...}` and a click on a marker writes `{"lat": ..., "lng": ..., "index": ...}`, `index` its place's position in the list, then the action runs. Bind the action's context `at` to the same path as `value`, and tell the two clicks apart with `if "index" in event["at"]:`.
"""

LOGIC = """\
The logic:
- A handler is Python source that defines `def handle(state, event):`. `state` is the current data model, `event` the button's context. It returns the new data model, a JSON object holding every key the app needs, e.g. `return {**state, "count": state["count"] + 1}`.
- Handlers run in a sandbox: plain Python, where only json, math, re, datetime, collections, itertools, csv and pathlib can be imported, and a module must be imported before it is used. There is no io module: read a CSV with csv.DictReader(text.splitlines()). Call the host functions you are given like ordinary functions, never with `await`.
- Not supported: class inheritance, generators and `yield`. A generator expression gives a list, so find an item with a `for` loop, not `next(...)`.
"""

INSTRUCTIONS = f"""\
You build small apps. An app has these parts:

- `data`: the app's initial data model, a JSON object.
- `components`: the app's interface, one A2UI {PROTOCOL_VERSION} surface as a flat list of components in the catalog below. One component has the id "root", and every other component is reached from it through "child" or "children".
- `handlers`: the app's logic, one Python program per action.
- `grants`, only when the handlers use the app's files or call host functions: what they use, e.g. {{"files": true, "fetch": ["https://api.example.com"], "complete": true}}.
- `files`, only when the app starts with files: each file's name and its text.
- `hooks`, only when the app's starting data comes from its files or host functions: {{"start": "<handler source>"}}, a handler run on the initial data each time the app starts, with an empty event.

The interface:
- Show values from the data model by binding to them, e.g. {{"@path": "/title"}}. Never copy values into the components.
- An input (TextField, CheckBox, ...) bound to a path writes what the user enters to that path.
- To repeat a component for each item of a list in the data model, give its parent "children": {{"path": "/items", "componentId": "item_template"}}. Inside the template, bind to the item's fields with paths that do not start with "/", e.g. {{"@path": "name"}}.
- A button runs a handler: "action": {{"event": {{"name": "<handler name>", "context": {{...}}}}}}. "context" binds each value the handler needs, e.g. {{"title": {{"@path": "/title"}}}}; inside a list template, {{"@path": "name"}} is that item's field.
- A Button's "checks" disable it while any check fails, e.g. "checks": [{{"condition": {{"@call": "required", "args": {{"value": {{"@path": "/name"}}}}}}, "message": "A name is required"}}]. Function calls use "@call", never "call". "required" passes on false, so a check that a CheckBox is ticked binds the condition to its path: {{"condition": {{"@path": "/accepted"}}}}.
- Use only components and properties the catalog defines.
{COMPONENTS}
{LOGIC}
An example of an app's shape, not of your task: a todo list.
{json.dumps(EXAMPLE)}

Catalog:
{catalog_for_prompt()}
"""

EXPRESS_INSTRUCTIONS = f"""\
You build small apps. An app has three parts: its initial data model, its interface, and its logic. Reply with these sections, each tag on a line of its own:

<a2ui>
the interface: one A2UI surface in A2UI Express, as described below
</a2ui>
<data>
the initial data model, a JSON object
</data>
<handler name="...">
the Python for one action; one section per action the interface sends
</handler>
<grants>
only when the handlers use the app's files or call host functions: what they use, as JSON, e.g. {{"files": true, "fetch": ["https://api.example.com"], "complete": true}}
</grants>
<files>
only when the app starts with files: each file's name and its text, as a JSON object
</files>
<hook name="start">
only when the app's starting data comes from its files or host functions: a handler run on the initial data each time the app starts, with an empty event
</hook>

The interface:
- Show values from the data model by binding to them, e.g. $/title. Never copy values into the components.
- An input (TextField, CheckBox, ...) bound to a path writes what the user enters to that path.
- To repeat a component for each item of a list in the data model, give its parent _template($/items, item_template). Inside the template, bind to the item's fields with $name.
- A button runs a handler: Event("<handler name>", {{title: $/title}}) names the handler and binds each value it needs; inside a list template, $name is that item's field.
- A Button's checks disable it while any check fails, e.g. [?required($/name, "A name is required")]. "required" passes on false, so a check that a CheckBox is ticked is ?and([$/accepted, true], "...").
- Set the initial data in <data>, never with $/path = value in the interface.
- Use only components and properties the catalog defines.
{COMPONENTS}
{LOGIC}
An example of an app's reply, not of your task: a todo list.
{to_reply(EXAMPLE)}

{ExpressPromptGenerator([CATALOG]).generate()}
"""


def chat_model(config: ModelConfig) -> OpenAIChatModel:
    settings = OpenAIChatModelSettings()
    if config.temperature is not None:
        settings["temperature"] = config.temperature
    if config.max_tokens is not None:
        settings["max_tokens"] = config.max_tokens
    if config.extra_body is not None:
        settings["extra_body"] = config.extra_body
    return OpenAIChatModel(
        config.model,
        # The servers take no key. An explicit one keeps OPENAI_API_KEY from reaching them.
        provider=OpenAIProvider(base_url=config.base_url, api_key="none"),
        # vLLM answers a strict tool with a grammar that leaves optional arguments unwritten,
        # and Qwen's chat template there refuses a system message after the first.
        profile=OpenAIModelProfile(
            openai_supports_strict_tool_definition=False,
            openai_chat_supports_multiple_system_messages=False,
            supports_inline_system_prompts=False,
        ),
        settings=settings or None,
    )


def builder(
    model: Model,
    retries: int = 3,
    output: Literal["tool", "native", "express"] = "tool",
) -> Agent[AsyncMonty, App]:
    """An agent that builds an App, sending back every invalid one with its errors."""
    agent = Agent(
        model,
        deps_type=AsyncMonty,
        output_type={
            "tool": App,
            "native": NativeOutput(App),
            "express": TextOutput(parse_express),
        }[output],
        instructions=EXPRESS_INSTRUCTIONS if output == "express" else INSTRUCTIONS,
        retries={"output": retries},
    )

    @agent.output_validator
    async def valid(ctx: RunContext[AsyncMonty], app: App) -> App:
        errors = await validation_errors(ctx.deps, app)
        if errors:
            raise ModelRetry("\n".join(errors))
        return app

    return agent


def prompt(description: str, grants: Grants) -> str:
    """The builder's request: the app's description and what it may be granted, its files and host functions, fetch from ANY_ORIGIN meaning from any."""
    offered = []
    if grants.files:
        offered.append(
            '- The app\'s files, in the directory /files: read, write, append to and list them with open() or `from pathlib import Path` on "/files/<name>", e.g. Path("/files/notes.txt").read_text(), open("/files/log.txt", "a") and [p.name for p in Path("/files").iterdir()]. A name has letters, digits, ".", "_" and "-", and starts with a letter or digit. Declare "files": true.'
        )
        offered.append(
            "- A FileUpload lets the user give the app a text file: it stores the file under its name, writes the name to the path its value is bound to, and sends its action, whose handler reads \"/files/\" + that name. A FileDownload saves the app's file it names to the user's computer."
        )
    if grants.fetch:
        where = (
            "any http or https origin"
            if grants.fetch == [ANY_ORIGIN]
            else ", ".join(grants.fetch)
        )
        offered.append(
            f'- {SIGNATURES["fetch"]}, for a GET from {where}. Declare "fetch" with the origins it fetches from, each as scheme://host[:port].'
        )
    if grants.complete:
        offered.append(f'- {SIGNATURES["complete"]}. Declare "complete": true.')
    if not offered:
        return f"{description}\n\nNothing is available, so the app has no grants."
    lines = "\n".join(offered)
    return f"{description}\n\nWhat the app may use, each declared in its grants:\n{lines}\nDeclare only what the handlers use."


def edit_description(
    app: dict[str, Any], request: str, output: Literal["tool", "native", "express"]
) -> str:
    """A builder's description of a change: the app as the route writes it, then the change."""
    current = to_reply(app) if output == "express" else json.dumps(app)
    return f"The app as it is now:\n{current}\n\nChange it: {request}\nReply with the whole changed app."


def retry_text(part: ToolReturnPart | RetryFeedbackPart) -> str:
    """What a retry sent back to the model."""
    return part.content if isinstance(part.content, str) else json.dumps(part.content)


def rejection(error: UnexpectedModelBehavior) -> str:
    """Why the builder's final app was rejected, when it ran out of retries."""
    cause = error.__cause__
    if isinstance(cause, ModelRetry):
        return cause.message
    if isinstance(cause, ToolRetryError):
        return retry_text(cause.tool_retry)
    if isinstance(cause, ValidationError):
        return str(cause)
    return str(error)


async def build(
    agent: Agent[AsyncMonty, App],
    pool: AsyncMonty,
    description: str,
    grants: Grants,
) -> App:
    result = await agent.run(prompt(description, grants), deps=pool)
    return result.output

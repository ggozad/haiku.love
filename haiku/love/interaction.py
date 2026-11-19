import copy
from collections.abc import Iterator, Sequence
from typing import Any

from a2ui.core.exceptions import A2uiError
from a2ui.core.resolution import ComponentNode, NodeResolver, is_writable
from pydantic import BaseModel, ConfigDict, TypeAdapter
from pydantic_monty import AsyncMonty

from haiku.love.app import (
    CATALOG,
    SURFACE_ID,
    App,
    action_names,
    message,
    operations,
    processor,
)
from haiku.love.host import Host
from haiku.love.runtime import HandlerFailed, act

INPUTS = {"TextField", "CheckBox", "ChoicePicker", "Slider", "DateTimeInput"}


class Fill(BaseModel):
    """Type `value` into the input bound to the data path `fill`."""

    model_config = ConfigDict(extra="forbid")

    fill: str
    value: Any


class Press(BaseModel):
    """Press the `item`-th component, in tree order, that sends the action `press`."""

    model_config = ConfigDict(extra="forbid")

    press: str
    item: int = 0


Step = Fill | Press
Script = TypeAdapter(list[Step])


class NotReachable(BaseModel):
    step: int
    message: str


class Rejected(BaseModel):
    """The renderer refused a filled value or a handler's new state."""

    step: int
    message: str


Failure = NotReachable | HandlerFailed | Rejected


class Played(BaseModel):
    """The final state, the state after each step that ran, and the failure that stopped it."""

    state: dict[str, Any]
    states: list[dict[str, Any]] = []
    failure: Failure | None = None


async def play(
    pool: AsyncMonty, app: App, script: Sequence[Step], host: Host
) -> Played:
    """Play the script through the app's surface, the way a renderer would.

    The app must pass `validation_errors()`. Stops at the first step that fails.
    """
    rendering = processor()
    rendering.process_messages(operations(app))
    surface = rendering.model.get_surface(SURFACE_ID)
    assert surface is not None
    root = NodeResolver(surface, CATALOG).root
    assert root is not None
    sent: list[dict[str, Any]] = []
    surface.on_action.subscribe(sent.append)
    names = {
        component["id"]: name
        for component in app.components
        for name in action_names([component])
    }

    def state() -> dict[str, Any]:
        return copy.deepcopy(surface.data_model.get("/"))

    async def take(index: int, step: Step) -> Failure | None:
        nodes = list(walk(root))
        if isinstance(step, Fill):
            inputs = [n for n in nodes if n.type in INPUTS and bound_to(n, step.fill)]
            if not inputs:
                return NotReachable(
                    step=index, message=f"no input is bound to '{step.fill}'"
                )
            inputs[0].props["value"].set(step.value)
            return None
        senders = [
            n
            for n in nodes
            if names.get(n.component_id) == step.press
            and callable(n.props.get("action"))
        ]
        if step.item >= len(senders):
            return NotReachable(
                step=index,
                message=f"no component sends '{step.press}'"
                if not senders
                else f"'{step.press}' is sent by {len(senders)} component"
                f"{'s' if len(senders) > 1 else ''}, not {step.item + 1}",
            )
        sent.clear()
        senders[step.item].props["action"]()
        if not sent:
            return NotReachable(
                step=index, message=f"the renderer rejected '{step.press}'"
            )
        new = await act(
            pool, app, state(), step.press, sent[0].get("context", {}), host
        )
        if isinstance(new, HandlerFailed):
            return new
        rendering.process_messages([message("updateDataModel", path="/", value=new)])
        return None

    states: list[dict[str, Any]] = []
    for index, step in enumerate(script):
        try:
            failure = await take(index, step)
        except A2uiError as error:
            failure = Rejected(step=index, message=str(error))
        if failure is not None:
            return Played(state=state(), states=states, failure=failure)
        states.append(state())
    return Played(state=state(), states=states)


def walk(node: ComponentNode) -> Iterator[ComponentNode]:
    yield node
    for value in node.props.values():
        for child in value if isinstance(value, list) else [value]:
            # A Tabs entry holds its child node in a dict.
            if isinstance(child, dict):
                child = child.get("child")
            if isinstance(child, ComponentNode):
                yield from walk(child)


def bound_to(node: ComponentNode, path: str) -> bool:
    binding = node.props.get("value")
    if not is_writable(binding):
        return False
    if binding.path.startswith("/"):
        return binding.path == path
    return f"{node.data_path.rstrip('/')}/{binding.path}" == path

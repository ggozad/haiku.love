import copy
from collections.abc import Iterator, Sequence
from typing import Any

from a2ui.core.exceptions import A2uiError
from a2ui.core.resolution import ComponentNode, NodeResolver, is_writable
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, model_validator
from pydantic_monty import AsyncMonty

from haiku.love.app import (
    CATALOG,
    MAX_FILE_BYTES,
    SURFACE_ID,
    App,
    action_names,
    clicked,
    file_name,
    markers,
    message,
    operations,
    processor,
)
from haiku.love.host import Host
from haiku.love.runtime import HandlerFailed, act, start

INPUTS = {"TextField", "CheckBox", "ChoicePicker", "Slider", "DateTimeInput"}


class Fill(BaseModel):
    """Type `value` into the input bound to the data path `fill`."""

    model_config = ConfigDict(extra="forbid")

    fill: str
    value: Any


class Press(BaseModel):
    """Press the `item`-th component, in tree order, that sends the action `press`; a negative `item` counts from the end.

    `within` narrows the senders to those inside a component of that type
    (for a Modal, inside its content). With `disabled`, the step asserts the
    sender is rendered and disabled by its checks, and presses nothing.
    """

    model_config = ConfigDict(extra="forbid")

    press: str
    item: int = 0
    within: str | None = None
    disabled: bool = False


class Upload(BaseModel):
    """Upload a text file named `name` through the FileUpload bound to the data path `upload`."""

    model_config = ConfigDict(extra="forbid")

    upload: str
    name: str
    content: str


class Pick(BaseModel):
    """Click the Map whose value binds the data path `pick`: on the map at `lat` and `lng`, or on the marker of the place at `index` in its list."""

    model_config = ConfigDict(extra="forbid", strict=True)

    pick: str
    lat: float | None = Field(None, ge=-90, le=90, allow_inf_nan=False)
    lng: float | None = Field(None, ge=-180, le=180, allow_inf_nan=False)
    index: int | None = Field(None, ge=0)

    @model_validator(mode="after")
    def one_place(self) -> "Pick":
        on_the_map = self.lat is not None and self.lng is not None
        coordinates = self.lat is not None or self.lng is not None
        if on_the_map == (self.index is not None) or coordinates != on_the_map:
            raise ValueError("a pick gives lat and lng, or index")
        return self


Step = Fill | Press | Upload | Pick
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
    """The state it started from, the final state, the state after each step that ran, and the failure that stopped it."""

    start: dict[str, Any]
    state: dict[str, Any]
    states: list[dict[str, Any]] = []
    failure: Failure | None = None


async def play(
    pool: AsyncMonty, app: App, script: Sequence[Step], host: Host
) -> Played:
    """Play the script through the app's surface, the way a renderer would, from the state its start hook gives.

    The app must pass `validation_errors()`. Stops at the first step that fails.
    """
    started = await start(pool, app, host)
    if isinstance(started, HandlerFailed):
        return Played(start=app.data, state=app.data, failure=started)
    rendering = processor()
    rendering.process_messages(operations(app.model_copy(update={"data": started})))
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
        if isinstance(step, Upload):
            return await upload(index, step, nodes)
        if isinstance(step, Pick):
            return await pick(index, step, nodes)
        senders = [
            n
            for n in nodes
            if n.type == "Button"
            and names.get(n.component_id) == step.press
            and (step.within is None or inside(n, step.within))
        ]
        where = f" within a {step.within}" if step.within else ""
        if not -len(senders) <= step.item < len(senders):
            which = (
                f"{-step.item} from the end" if step.item < 0 else f"{step.item + 1}"
            )
            return NotReachable(
                step=index,
                message=f"no component{where} sends '{step.press}'"
                if not senders
                else f"'{step.press}' is sent by {len(senders)} component"
                f"{'s' if len(senders) > 1 else ''}{where}, not {which}",
            )
        sender = senders[step.item]
        if step.disabled:
            if sender.is_valid:
                return NotReachable(step=index, message=f"'{step.press}' is enabled")
            return None
        if not sender.is_valid:
            return NotReachable(
                step=index,
                message=f"'{step.press}' is disabled: "
                + "; ".join(sender.validation_errors),
            )
        return await send(index, sender, step.press)

    async def upload(
        index: int, step: Upload, nodes: list[ComponentNode]
    ) -> Failure | None:
        uploads = [
            n for n in nodes if n.type == "FileUpload" and bound_to(n, step.upload)
        ]
        if not uploads:
            return NotReachable(
                step=index, message=f"no FileUpload is bound to '{step.upload}'"
            )
        if len(step.content.encode()) > MAX_FILE_BYTES:
            return Rejected(
                step=index, message=f"the file is over {MAX_FILE_BYTES} bytes"
            )
        name = file_name(step.name)
        host.files[name] = step.content
        uploads[0].props["value"].set(name)
        return await send(index, uploads[0], names[uploads[0].component_id])

    async def pick(
        index: int, step: Pick, nodes: list[ComponentNode]
    ) -> Failure | None:
        maps = [n for n in nodes if n.type == "Map" and bound_to(n, step.pick)]
        if not maps:
            return NotReachable(step=index, message=f"no Map is bound to '{step.pick}'")
        if step.index is None:
            lat, lng = clicked(step.lat or 0.0, step.lng or 0.0)
            at: dict[str, Any] = {"lat": lat, "lng": lng}
        else:
            found = [
                m for m in markers(maps[0].props["data"].value) if m.index == step.index
            ]
            if not found:
                return NotReachable(
                    step=index,
                    message=f"the Map bound to '{step.pick}' has no marker at index {step.index}",
                )
            at = {"lat": found[0].lat, "lng": found[0].lng, "index": step.index}
        maps[0].props["value"].set(at)
        return await send(index, maps[0], names[maps[0].component_id])

    async def send(index: int, sender: ComponentNode, name: str) -> Failure | None:
        sent.clear()
        sender.props["action"]()
        if not sent:
            return NotReachable(step=index, message=f"the renderer rejected '{name}'")
        new = await act(pool, app, state(), name, sent[0].get("context", {}), host)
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
            return Played(start=started, state=state(), states=states, failure=failure)
        states.append(state())
    return Played(start=started, state=state(), states=states)


def walk(node: ComponentNode) -> Iterator[ComponentNode]:
    yield node
    for value in node.props.values():
        for child in value if isinstance(value, list) else [value]:
            # A Tabs entry holds its child node in a dict.
            if isinstance(child, dict):
                child = child.get("child")
            if isinstance(child, ComponentNode):
                yield from walk(child)


def inside(node: ComponentNode, kind: str) -> bool:
    """Whether an ancestor is a `kind`. Inside a Modal means inside its content."""
    child, parent = node, node.parent
    while parent is not None:
        if parent.type == kind and (
            kind != "Modal" or parent.props.get("content") is child
        ):
            return True
        child, parent = parent, parent.parent
    return False


def bound_to(node: ComponentNode, path: str) -> bool:
    binding = node.props.get("value")
    if not is_writable(binding):
        return False
    if binding.path.startswith("/"):
        return binding.path == path
    return f"{node.data_path.rstrip('/')}/{binding.path}" == path

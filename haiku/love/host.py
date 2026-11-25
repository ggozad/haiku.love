from collections.abc import Callable
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

from haiku.love.app import App, origin

HostFunction = Literal["read_file", "write_file", "list_files", "fetch", "complete"]


class Fixture(BaseModel):
    """What the host answers with: files at the start, a body per URL, model replies in order."""

    model_config = ConfigDict(extra="forbid")

    files: dict[str, str] = {}
    responses: dict[str, str] = {}
    completions: list[str] = []


# ponytail: the fakes answer at once, so host calls carry no deadline here.
# Real I/O and its deadlines live in the browser runtime.
class Host:
    """Deterministic host functions for one run of an app, refusing and recording what its grants do not allow."""

    def __init__(self, fixture: Fixture, app: App) -> None:
        self.files = dict(fixture.files)
        self.grants = app.grants
        self._starting = app.files
        self._responses = fixture.responses
        self._completions = list(fixture.completions)
        self.prompts: list[str] = []
        self.refused: list[str] = []

    def functions(self) -> dict[str, Callable[..., Any]]:
        """Every host name, so a call to an ungranted one is recorded too."""
        every: dict[str, tuple[bool, Callable[..., Any]]] = {
            "read_file": (self.grants.files, self.read_file),
            "write_file": (self.grants.files, self.write_file),
            "list_files": (self.grants.files, self.list_files),
            "fetch": (bool(self.grants.fetch), self.fetch),
            "complete": (self.grants.complete, self.complete),
        }
        return {
            name: function if granted else self.ungranted(name)
            for name, (granted, function) in every.items()
        }

    def ungranted(self, name: str) -> Callable[..., Any]:
        def refuse(*args: Any, **kwargs: Any) -> Any:
            self.refused.append(f"{name}: not granted")
            raise NameError(f"name '{name}' is not defined")

        return refuse

    def read_file(self, path: str) -> str:
        if path in self.files:
            return self.files[path]
        if path in self._starting:
            return self._starting[path]
        raise FileNotFoundError(path)

    def write_file(self, path: str, content: str) -> None:
        self.files[path] = content

    def list_files(self) -> list[str]:
        return sorted({**self._starting, **self.files})

    def fetch(self, url: str) -> str:
        if origin(url) not in self.grants.fetch:
            refusal = f"{url}: not an origin the app is granted"
            self.refused.append(f"fetch {refusal}")
            raise PermissionError(refusal)
        if url not in self._responses:
            raise ConnectionError(f"no response for {url}")
        return self._responses[url]

    def complete(self, prompt: str) -> str:
        self.prompts.append(prompt)
        if not self._completions:
            raise RuntimeError("no completion left")
        return self._completions.pop(0)

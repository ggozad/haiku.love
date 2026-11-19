from collections.abc import Callable
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

HostFunction = Literal["read_file", "write_file", "fetch", "complete"]


class Fixture(BaseModel):
    """What the host answers with: files at the start, a body per URL, model replies in order."""

    model_config = ConfigDict(extra="forbid")

    files: dict[str, str] = {}
    responses: dict[str, str] = {}
    completions: list[str] = []


# ponytail: the fakes answer at once, so host calls carry no deadline here.
# Real I/O and its deadlines live in the browser runtime.
class Host:
    """Deterministic host functions for one run of an app."""

    def __init__(self, fixture: Fixture, grants: list[HostFunction]) -> None:
        self.files = dict(fixture.files)
        self.grants = grants
        self._responses = fixture.responses
        self._completions = list(fixture.completions)
        self.prompts: list[str] = []

    def functions(self) -> dict[str, Callable[..., Any]]:
        every: dict[str, Callable[..., Any]] = {
            "read_file": self.read_file,
            "write_file": self.write_file,
            "fetch": self.fetch,
            "complete": self.complete,
        }
        return {name: every[name] for name in self.grants}

    def read_file(self, path: str) -> str:
        if path not in self.files:
            raise FileNotFoundError(path)
        return self.files[path]

    def write_file(self, path: str, content: str) -> None:
        self.files[path] = content

    def fetch(self, url: str) -> str:
        if url not in self._responses:
            raise ConnectionError(f"no response for {url}")
        return self._responses[url]

    def complete(self, prompt: str) -> str:
        self.prompts.append(prompt)
        if not self._completions:
            raise RuntimeError("no completion left")
        return self._completions.pop(0)

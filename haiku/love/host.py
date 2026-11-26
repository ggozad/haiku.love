from collections.abc import Callable
from pathlib import PurePosixPath
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict
from pydantic_monty import NOT_HANDLED, MontyFileHandle

from haiku.love.app import FILE_NAME, App, origin

HostFunction = Literal["read_file", "write_file", "list_files", "fetch", "complete"]
FILES = PurePosixPath("/files")
# The calls that also answer for /files itself.
DIRECTORY_CALLS = {"Path.iterdir", "Path.exists", "Path.is_file", "Path.is_dir"}
# The OS calls an app's file access comes down to, open() included.
FILE_CALLS = {
    "open",
    "Path.read_text",
    "Path.write_text",
    "Path.append_text",
    "Path.iterdir",
    "Path.exists",
    "Path.is_file",
    "Path.is_dir",
}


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

    def os(
        self,
        *,
        name: str,
        args: tuple[Any, ...],
        kwargs: dict[str, Any],
        is_async: bool,
        **_: Any,
    ) -> Any:
        """Answers an OS call on the app's files in /files, as its grant allows, and leaves every other call to Monty."""
        on_a_path = name == "open" or name.startswith("Path.")
        if name not in FILE_CALLS and (self.grants.files or not on_a_path):
            return NOT_HANDLED
        path = PurePosixPath(args[0])
        denied = PermissionError(f"Permission denied: '{path}'")
        if not self.grants.files:
            self.refused.append("files: not granted")
            raise denied
        if path == FILES and name in DIRECTORY_CALLS:
            if name == "Path.iterdir":
                return [FILES / file for file in self.list_files()]
            return name != "Path.is_file"
        if path.parent != FILES or not FILE_NAME.fullmatch(path.name):
            self.refused.append(f"files: {path} is not an app file")
            raise denied
        file = path.name
        stored = self.files.get(file, self._starting.get(file))
        match name:
            case "Path.read_text":
                if stored is None:
                    raise FileNotFoundError(str(path))
                return stored
            case "Path.write_text" | "Path.append_text":
                text = args[1]
                kept = (stored or "") if name == "Path.append_text" else ""
                self.files[file] = kept + text
                return len(text)
            case "Path.iterdir":
                raise NotADirectoryError(str(path))
            case "Path.exists" | "Path.is_file":
                return stored is not None
            case "Path.is_dir":
                return False
        mode = args[1]
        if mode not in ("r", "w", "a"):
            raise denied
        if mode == "r" and stored is None:
            raise FileNotFoundError(str(path))
        if mode != "r":
            self.files[file] = (stored or "") if mode == "a" else ""
        return MontyFileHandle(str(path), mode)

import ipaddress
import re
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

HOST_NAME = re.compile(
    r"[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)*"
)


class ModelConfig(BaseModel):
    """A chat model behind an OpenAI-compatible API.

    `extra_body` is sent with every request as is, for server-specific keys
    such as vLLM's `chat_template_kwargs`. `output` is how the builder asks
    for its app: through an output tool, or as JSON constrained by the schema.
    """

    model_config = ConfigDict(extra="forbid")

    model: str
    base_url: str
    temperature: float | None = None
    max_tokens: int | None = Field(default=None, gt=0)
    extra_body: dict[str, Any] | None = None
    output: Literal["tool", "native", "express"] = "tool"


class Config(BaseModel):
    """The named models, `app_model` (the one apps reach with `complete`, the chat's model when unset) and `fetch_allow` (hosts an app may fetch from at addresses that are not public)."""

    model_config = ConfigDict(extra="forbid")

    models: dict[str, ModelConfig]
    app_model: str | None = None
    fetch_allow: list[str] = []

    @field_validator("fetch_allow")
    @classmethod
    def hosts(cls, hosts: list[str]) -> list[str]:
        return [host_of(host) for host in hosts]

    @model_validator(mode="after")
    def known_app_model(self) -> "Config":
        if self.app_model is not None and self.app_model not in self.models:
            raise ValueError(f"app_model '{self.app_model}' is not one of the models")
        return self


def host_of(text: str) -> str:
    """A host as a URL's hostname gives it: a lower-case name, or an address without brackets."""
    bare = text.removeprefix("[").removesuffix("]")
    try:
        return str(ipaddress.ip_address(bare))
    except ValueError:
        if HOST_NAME.fullmatch(text):
            return text
    raise ValueError(f"'{text}' is not a host name or an address")


def load_config(path: Path | None = None) -> Config:
    """The config at `path`, else haiku.love.local.yaml when it exists, else haiku.love.yaml."""
    if path is None:
        local = Path("haiku.love.local.yaml")
        path = local if local.exists() else Path("haiku.love.yaml")
    return Config.model_validate(yaml.safe_load(path.read_text()))

from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field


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
    model_config = ConfigDict(extra="forbid")

    models: dict[str, ModelConfig]


def load_config(path: Path = Path("haiku.love.yaml")) -> Config:
    return Config.model_validate(yaml.safe_load(path.read_text()))

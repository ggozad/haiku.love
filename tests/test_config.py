from pathlib import Path

import pytest
from pydantic import ValidationError

from haiku.love.config import ModelConfig, load_config

ROOT = Path(__file__).parent.parent


def test_load_config_reads_named_models(tmp_path: Path):
    path = tmp_path / "haiku.love.yaml"
    path.write_text(
        """
models:
  qwen:
    model: Inferact/Qwen3.8-27B-NVFP4
    base_url: http://gpu-box:11439/v1
    extra_body:
      chat_template_kwargs:
        reasoning_effort: low
  small:
    model: gemma4:e4b
    base_url: http://localhost:11434/v1
    temperature: 0.2
    max_tokens: 4096
"""
    )

    config = load_config(path)

    assert config.models == {
        "qwen": ModelConfig(
            model="Inferact/Qwen3.8-27B-NVFP4",
            base_url="http://gpu-box:11439/v1",
            extra_body={"chat_template_kwargs": {"reasoning_effort": "low"}},
        ),
        "small": ModelConfig(
            model="gemma4:e4b",
            base_url="http://localhost:11434/v1",
            temperature=0.2,
            max_tokens=4096,
        ),
    }


def test_repository_config_loads():
    config = load_config(ROOT / "haiku.love.yaml")

    assert {"qwen", "gemma"} <= config.models.keys()


def test_load_config_rejects_unknown_fields(tmp_path: Path):
    path = tmp_path / "haiku.love.yaml"
    path.write_text(
        """
models:
  qwen:
    model: Inferact/Qwen3.8-27B-NVFP4
    base_url: http://gpu-box:11439/v1
    temprature: 0.2
"""
    )

    with pytest.raises(ValidationError, match="temprature"):
        load_config(path)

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
    base_url: http://models.example:8000/v1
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
            base_url="http://models.example:8000/v1",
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
    base_url: http://models.example:8000/v1
    temprature: 0.2
"""
    )

    with pytest.raises(ValidationError, match="temprature"):
        load_config(path)


def test_a_model_builds_with_tool_output_unless_told_otherwise(tmp_path: Path):
    path = tmp_path / "haiku.love.yaml"
    path.write_text(
        """
models:
  a: {model: m, base_url: "http://localhost:1/v1"}
  b: {model: m, base_url: "http://localhost:1/v1", output: native}
"""
    )

    config = load_config(path)

    assert config.models["a"].output == "tool"
    assert config.models["b"].output == "native"


def test_an_unknown_output_mode_is_rejected(tmp_path: Path):
    path = tmp_path / "haiku.love.yaml"
    path.write_text(
        'models:\n  a: {model: m, base_url: "http://localhost:1/v1", output: text}\n'
    )

    with pytest.raises(ValidationError, match="output"):
        load_config(path)


MODELS = 'models:\n  a: {model: m, base_url: "http://localhost:1/v1"}\n'


def test_the_app_model_and_the_fetch_allowance_are_unset_by_default(tmp_path: Path):
    path = tmp_path / "haiku.love.yaml"
    path.write_text(MODELS)

    config = load_config(path)

    assert (config.app_model, config.fetch_allow) == (None, [])


def test_the_app_model_and_the_fetch_allowance_load(tmp_path: Path):
    path = tmp_path / "haiku.love.yaml"
    path.write_text(
        MODELS + "app_model: a\nfetch_allow: [inference, 10.0.0.2, '[::1]']\n"
    )

    config = load_config(path)

    assert config.app_model == "a"
    assert config.fetch_allow == ["inference", "10.0.0.2", "::1"]


def test_an_app_model_that_is_not_a_model_is_rejected(tmp_path: Path):
    path = tmp_path / "haiku.love.yaml"
    path.write_text(MODELS + "app_model: b\n")

    with pytest.raises(ValidationError, match="app_model 'b' is not one of the models"):
        load_config(path)


@pytest.mark.parametrize(
    "host", ["http://inference", "Inference", "a b", "", "infer_ence"]
)
def test_a_fetch_allowance_that_is_not_a_host_is_rejected(tmp_path: Path, host: str):
    path = tmp_path / "haiku.love.yaml"
    path.write_text(MODELS + f"fetch_allow: ['{host}']\n")

    with pytest.raises(ValidationError, match="is not a host name or an address"):
        load_config(path)


def test_load_config_reads_the_local_file_when_there_is_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "haiku.love.yaml").write_text(
        "models:\n  shipped:\n    model: m\n    base_url: http://a/v1\n"
    )
    assert list(load_config().models) == ["shipped"]

    (tmp_path / "haiku.love.local.yaml").write_text(
        "models:\n  mine:\n    model: m\n    base_url: http://b/v1\n"
    )
    assert list(load_config().models) == ["mine"]

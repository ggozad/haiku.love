from pathlib import Path

import pytest

from haiku.love.telemetry import configure_logfire


def test_configure_logfire_says_whether_a_token_is_set(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("LOGFIRE_TOKEN", raising=False)

    assert configure_logfire() is False

    monkeypatch.setenv("LOGFIRE_TOKEN", "pylf_v1_eu_test")

    assert configure_logfire() is True

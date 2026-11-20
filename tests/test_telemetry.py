import threading
from collections.abc import Iterator
from pathlib import Path

import logfire
import pytest
from logfire._internal.config import LogfireConfig

from haiku.love.telemetry import configure_logfire


@pytest.fixture
def offline_logfire(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    # The token check calls the Logfire API from its own thread.
    monkeypatch.setattr(
        LogfireConfig, "_initialize_credentials_from_token", lambda self, token: None
    )
    yield
    for thread in threading.enumerate():
        if thread.name == "check_logfire_token":
            thread.join()
    logfire.configure(send_to_logfire=False, console=False)


def test_configure_logfire_says_whether_a_token_is_set(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, offline_logfire: None
):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("LOGFIRE_TOKEN", raising=False)

    assert configure_logfire() is False

    monkeypatch.setenv("LOGFIRE_TOKEN", "pylf_v1_eu_test")

    assert configure_logfire() is True

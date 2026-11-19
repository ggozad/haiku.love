from collections.abc import AsyncIterator

import pydantic_ai.models
import pytest
from pydantic_monty import AsyncMonty

setattr(pydantic_ai.models, "ALLOW_MODEL_REQUESTS", False)


@pytest.fixture
async def pool() -> AsyncIterator[AsyncMonty]:
    async with AsyncMonty() as pool:
        yield pool


@pytest.fixture
def allow_model_requests(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pydantic_ai.models, "ALLOW_MODEL_REQUESTS", True)


@pytest.fixture(scope="module")
def vcr_config() -> dict[str, list[str]]:
    return {"filter_headers": ["authorization"]}

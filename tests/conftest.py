from collections.abc import AsyncIterator

import pytest
from pydantic_monty import AsyncMonty


@pytest.fixture
async def pool() -> AsyncIterator[AsyncMonty]:
    async with AsyncMonty() as pool:
        yield pool

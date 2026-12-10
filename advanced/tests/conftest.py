import sys
from pathlib import Path

import pytest

# `advanced/` is not an installed package: make `case_review` importable for the tests.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"

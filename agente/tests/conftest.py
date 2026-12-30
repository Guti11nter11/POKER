import pytest

from farol.brain import Brain


@pytest.fixture(scope="session")
def brain() -> Brain:
    return Brain()

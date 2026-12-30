import random

import pytest

from farol import brain as brain_module
from farol.brain import Brain


@pytest.fixture(scope="session")
def brain() -> Brain:
    return Brain()


@pytest.fixture(autouse=True)
def same_luck(monkeypatch, request):
    """Fuera de las pruebas el azar es del sistema operativo; aquí, el mismo en cada ejecución."""
    rng = random.Random(request.node.name)
    monkeypatch.setattr(brain_module, "random_seed", lambda: rng.getrandbits(52))

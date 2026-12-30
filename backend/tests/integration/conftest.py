import pytest

from tests.integration.helpers import World, make_world


@pytest.fixture
def a() -> World:
    return make_world()


@pytest.fixture
def b() -> World:
    return make_world()

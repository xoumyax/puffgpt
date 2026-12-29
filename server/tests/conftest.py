import pytest

from puffgpt.store import Store


@pytest.fixture
def store(tmp_path):
    s = Store.open(tmp_path / "data", mount=None)
    yield s
    s.close()

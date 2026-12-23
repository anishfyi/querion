import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))


@pytest.fixture
async def app(tmp_path):
    import shop
    made = shop.app(tmp_path)
    await made.library.open()
    yield made
    await made.store.close()

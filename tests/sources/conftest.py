from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))


@pytest.fixture(scope="session")
def docker():
    if subprocess.run(["docker", "info"], capture_output=True).returncode:
        pytest.skip("Docker isn't running")

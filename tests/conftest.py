from pathlib import Path

import pytest

from ainotes.config import Settings
from ainotes.core import Vault


@pytest.fixture
def vault(tmp_path: Path) -> Vault:
    result = Vault(Settings(vault=tmp_path / "notes vault", git_auto_commit=False))
    result.initialize()
    return result

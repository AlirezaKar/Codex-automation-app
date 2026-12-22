from pathlib import Path
import shutil

import pytest

from core.config_manager import Config
from core.runtime import Runtime


@pytest.fixture
def config(tmp_path):
    shutil.copyfile(Path(__file__).resolve().parents[1] / "config.yaml", tmp_path / "config.yaml")
    (tmp_path / ".env").write_text(
        "DASHBOARD_PASSWORD=fixture-example-password\n"
        "SESSION_SECRET=fixture-example-signing-secret-not-for-deployments\n"
        "NTFY_TOKEN=fixture-ntfy-token\nTELEGRAM_BOT_TOKEN=1234:fixture-telegram\n",
        encoding="utf-8",
    )
    return Config(tmp_path)


@pytest.fixture
def runtime(config):
    service = Runtime(config)
    service.db.migrate()
    yield service
    service.db.engine.dispose()

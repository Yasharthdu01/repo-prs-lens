import os
import sys
import tempfile
from pathlib import Path

_TMP = Path(tempfile.mkdtemp(prefix="repolens-test-"))
os.environ.update(
    {
        "DATABASE_URL": f"sqlite:///{_TMP / 'test.db'}",
        "LLM_PROVIDER": "fake",
        "QUEUE_MODE": "inline",
        "ALLOW_LOCAL_REPOS": "true",
        "WORKDIR": str(_TMP / "work"),
        "GITHUB_WEBHOOK_SECRET": "test-secret",
        "GITHUB_TOKEN": "",
        "GITHUB_APP_ID": "",
        "RATE_LIMIT_PER_MINUTE": "0",
        "DAILY_SPEND_CAP_USD": "0",
    }
)
sys.path.insert(0, str(Path(__file__).parent))

import pytest  # noqa: E402
from fixture_repo import build_fixture_repo  # noqa: E402

from app.db import init_db  # noqa: E402

init_db()


@pytest.fixture(scope="session")
def fixture_repo() -> Path:
    return build_fixture_repo(_TMP / "src")


@pytest.fixture(scope="session")
def client():
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as c:
        yield c

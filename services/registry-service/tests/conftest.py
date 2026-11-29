import os
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import make_url, text

# main.py refuses to import without DATABASE_URL. Overwrite (not setdefault) any shell value with a file
# that never exists, so a test that forgets to set its own URL gets 503, never a real database.
os.environ["DATABASE_URL"] = "sqlite:///__tests_must_set_DATABASE_URL__.db"
os.environ["AWS_S3_BUCKET"] = "test-bucket"
os.environ["AWS_REGION"] = "us-east-1"

import config  # noqa: E402
import db  # noqa: E402
from main import app  # noqa: E402
from schema import load  # noqa: E402

SERVICE_DIR = Path(__file__).resolve().parents[1]

DEMO_FARM = "b7e2c0a0-3c1d-4f0a-9a11-0c5d2e6f1001"
EAST_FARM = "a9c1e4b2-6f70-4d8e-a144-3f8b5c904004"
NORTH_BLOCK = "c8f3d1b0-4d2e-5a1b-8b22-1d6e3f702002"


TEST_POSTGRES_URL = os.environ.get("TEST_POSTGRES_URL")
BACKENDS = ["sqlite"] + (["postgres"] if TEST_POSTGRES_URL else [])
requires_postgres = pytest.mark.skipif(not TEST_POSTGRES_URL, reason="set TEST_POSTGRES_URL")


@pytest.fixture(autouse=True)
def _no_real_aws(tmp_path_factory, monkeypatch: pytest.MonkeyPatch):
    """Every test: fake credentials and no credential files, so nothing can sign in to a real AWS account,
    even on a laptop with ~/.aws/credentials or AWS_PROFILE set. Photo tests add moto on top."""
    nowhere = tmp_path_factory.getbasetemp() / "no-aws-config"
    for name in ("AWS_PROFILE", "AWS_DEFAULT_PROFILE", "AWS_ENDPOINT_URL", "AWS_ENDPOINT_URL_S3"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setenv("AWS_SESSION_TOKEN", "testing")
    monkeypatch.setenv("AWS_SHARED_CREDENTIALS_FILE", str(nowhere / "credentials"))
    monkeypatch.setenv("AWS_CONFIG_FILE", str(nowhere / "config"))
    monkeypatch.setenv("AWS_EC2_METADATA_DISABLED", "true")


@pytest.fixture(autouse=True)
def _fresh_settings():
    config.get_settings.cache_clear()
    yield
    config.get_settings.cache_clear()


@pytest.fixture(scope="session")
def postgres_url(worker_id: str) -> str:
    """This xdist worker's own database on the TEST_POSTGRES_URL server, so parallel workers never share one."""
    name = f"registry_test_{worker_id}"
    admin = db.get_engine(db.engine_url(TEST_POSTGRES_URL))
    with admin.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        conn.exec_driver_sql(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        conn.exec_driver_sql(f'CREATE DATABASE "{name}"')
    return make_url(TEST_POSTGRES_URL).set(database=name).render_as_string(hide_password=False)


@pytest.fixture(params=BACKENDS)
def client(request, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    """A client backed by a freshly seeded database (SQLite in a temp folder, or this worker's Postgres database)."""
    if request.param == "postgres":
        url = request.getfixturevalue("postgres_url")
        with db.get_engine(db.engine_url(url)).begin() as conn:
            conn.exec_driver_sql("DROP SCHEMA public CASCADE")
            conn.exec_driver_sql("CREATE SCHEMA public")
            load(conn, "schema.sql", "catalogue.sql", "demo.sql")
        monkeypatch.setenv("DATABASE_URL", url)
    else:
        path = tmp_path / "registry.db"
        subprocess.run(["bash", str(SERVICE_DIR / "seed_registry.sh"), str(path)], check=True, capture_output=True)
        monkeypatch.setenv("DATABASE_URL", f"sqlite:///{path}")
    return TestClient(app)


@pytest.fixture
def plot_body() -> dict:
    return {
        "farm_id": DEMO_FARM,
        "name": "South block",
        "area_m2": 1000,
        "crop_id": "tomato",
        "planting_date": "2026-03-01",
        "soil_id": "loam",
        "row_spacing_m": 1.5,
        "emitter_spacing_m": 0.4,
        "emitter_id": "dripnet-pc-1.0",
        "lat": 31.25,
        "lon": 34.79,
    }


def assert_problem(response, status: int, code: str) -> dict:
    assert response.status_code == status, response.text
    assert response.headers["content-type"] == "application/problem+json"
    body = response.json()
    assert body["type"] == "about:blank"
    assert body["status"] == status
    assert body["code"] == code
    assert body["title"] and body["detail"]
    return body


class _RacingConnection:
    """A real connection that lets another writer commit `race` just before the first statement starting with `before`."""

    def __init__(self, conn, before: str, race: str, params: dict):
        self._conn, self._before, self._race, self._params = conn, before, race, params
        self._raced = False

    def execute(self, statement, *args, **kwargs):
        if not self._raced and str(statement).lstrip().startswith(self._before):
            self._raced = True
            with db.get_engine(db.database_url()).begin() as other:
                other.execute(text(self._race), self._params)
        return self._conn.execute(statement, *args, **kwargs)

    def __getattr__(self, name):
        return getattr(self._conn, name)


@pytest.fixture
def race(client):
    """race(before, sql, params): another client commits `sql` right before the route runs a statement starting with `before`."""

    def install(before: str, sql: str, params: dict) -> None:
        def racing_db():
            real = db.get_db()
            try:
                yield _RacingConnection(next(real), before, sql, params)
            finally:
                real.close()

        app.dependency_overrides[db.get_db] = racing_db

    yield install
    app.dependency_overrides.pop(db.get_db, None)

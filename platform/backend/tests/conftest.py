import pytest
from sqlalchemy import create_engine
from fastapi.testclient import TestClient
from app import db
from app.main import app
from app.config import FIXTURES


@pytest.fixture
def api(tmp_path, monkeypatch):
    engine = create_engine("sqlite:///" + str(tmp_path / "test.db"))
    monkeypatch.setattr(db, "engine", engine)
    with TestClient(app, base_url="http://testserver/api/v1/") as client:
        yield client


@pytest.fixture
def contracts():
    return FIXTURES

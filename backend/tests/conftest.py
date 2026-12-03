import pytest
from fastapi.testclient import TestClient

from app import datastore, workspace
from app.main import app

PASSWORD = "secret123"


def authenticate(client: TestClient, email: str = "tester@example.com") -> str:
    response = client.post("/api/auth/register", json={"email": email, "name": "Tester", "password": PASSWORD})
    token = response.json()["token"]
    client.headers.update({"Authorization": f"Bearer {token}"})
    return token


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    """کلاینت متصل به یک فضای کاری موقت و کاربر واردشده."""
    monkeypatch.setattr(datastore, "DATA_DIR", tmp_path)
    monkeypatch.setattr(datastore, "MANIFEST_PATH", tmp_path / "manifest.json")
    monkeypatch.setattr(workspace, "STORE_PATH", tmp_path / "workspace.json")
    client = TestClient(app)
    authenticate(client)
    return client

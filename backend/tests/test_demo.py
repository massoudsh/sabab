import pytest
from fastapi.testclient import TestClient

from app import datastore, demo, workspace
from app.main import app


@pytest.fixture
def demo_client(tmp_path, monkeypatch):
    monkeypatch.setattr(datastore, "DATA_DIR", tmp_path)
    monkeypatch.setattr(datastore, "MANIFEST_PATH", tmp_path / "manifest.json")
    monkeypatch.setattr(workspace, "STORE_PATH", tmp_path / "workspace.json")
    monkeypatch.setenv("CHERA_DEMO", "1")
    demo.seed(force=True)
    return TestClient(app)


@pytest.fixture
def plain_client(tmp_path, monkeypatch):
    monkeypatch.setattr(datastore, "DATA_DIR", tmp_path)
    monkeypatch.setattr(datastore, "MANIFEST_PATH", tmp_path / "manifest.json")
    monkeypatch.setattr(workspace, "STORE_PATH", tmp_path / "workspace.json")
    monkeypatch.delenv("CHERA_DEMO", raising=False)
    return TestClient(app)


def test_demo_status_reports_disabled_by_default(plain_client):
    assert plain_client.get("/api/demo").json() == {"enabled": False}
    assert plain_client.get("/api/datasets").status_code == 401


def test_demo_mode_allows_access_without_token(demo_client):
    assert demo_client.get("/api/demo").json()["enabled"] is True
    datasets = demo_client.get("/api/datasets").json()
    assert datasets["total"] >= 1
    assert datasets["items"][0]["rows"] > 0


def test_demo_dataset_supports_analysis(demo_client):
    dataset_id = demo_client.get("/api/datasets").json()["items"][0]["id"]
    assert demo_client.get(f"/api/datasets/{dataset_id}").status_code == 200
    assert demo_client.get(f"/api/datasets/{dataset_id}/insights").status_code == 200
    answer = demo_client.post("/api/ask", json={"dataset_id": dataset_id, "question": "فروش به تفکیک محصول چقدر است؟"}).json()
    assert answer["ok"] is True
    assert answer["chart"]["labels"]


def test_demo_seeds_metrics_kpis_and_questions(demo_client):
    dataset_id = demo_client.get("/api/datasets").json()["items"][0]["id"]
    assert demo_client.get(f"/api/metrics?dataset_id={dataset_id}").json()
    assert demo_client.get(f"/api/saved-questions?dataset_id={dataset_id}").json()
    kpis = demo_client.get(f"/api/datasets/{dataset_id}/kpis").json()
    assert any(card["target"] is not None for card in kpis)


def test_demo_writes_are_allowed(demo_client):
    dataset_id = demo_client.get("/api/datasets").json()["items"][0]["id"]
    created = demo_client.post("/api/saved-questions", json={"dataset_id": dataset_id, "question": "مجموع هزینه چقدر است؟"})
    assert created.status_code == 200


def test_demo_seed_is_idempotent(demo_client):
    before = demo_client.get("/api/datasets").json()["total"]
    assert demo.seed() is False
    assert demo_client.get("/api/datasets").json()["total"] == before


def test_demo_reset_restores_original_data(demo_client):
    dataset_id = demo_client.get("/api/datasets").json()["items"][0]["id"]
    demo_client.post("/api/saved-questions", json={"dataset_id": dataset_id, "question": "پرسش موقت"})
    demo_client.delete(f"/api/datasets/{dataset_id}")

    assert demo_client.post("/api/demo/reset").status_code == 200
    restored = demo_client.get("/api/datasets").json()
    assert restored["total"] >= 1
    questions = demo_client.get(f"/api/saved-questions?dataset_id={restored['items'][0]['id']}").json()
    assert all(item["question"] != "پرسش موقت" for item in questions)


def test_demo_reset_rejected_when_disabled(plain_client):
    assert plain_client.post("/api/demo/reset").status_code == 401

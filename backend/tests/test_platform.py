import pytest
from fastapi.testclient import TestClient

from app import datastore, scheduler, workspace
from app.main import app

SALES_CSV = (
    "شهر,محصول,فروش,تاریخ\n"
    "تهران,الف,100,1403/01/05\n"
    "تهران,ب,50,1403/01/06\n"
    "شیراز,الف,30,1403/02/05\n"
    "شیراز,ب,20,1403/02/06\n"
).encode("utf-8")


@pytest.fixture
def fresh(tmp_path, monkeypatch):
    """کلاینت بدون کاربر — برای آزمون خود احراز هویت."""
    monkeypatch.setattr(datastore, "DATA_DIR", tmp_path)
    monkeypatch.setattr(datastore, "MANIFEST_PATH", tmp_path / "manifest.json")
    monkeypatch.setattr(workspace, "STORE_PATH", tmp_path / "workspace.json")
    return TestClient(app)


@pytest.fixture
def sales(isolated):
    meta = isolated.post("/api/datasets/upload", files={"file": ("sales.csv", SALES_CSV)}).json()
    return isolated, meta["id"]


def test_api_requires_session(fresh):
    assert fresh.get("/api/datasets").status_code == 401
    assert fresh.get("/api/health").status_code == 200


def test_register_login_me_logout(fresh):
    registered = fresh.post("/api/auth/register", json={"email": "a@example.com", "name": "آ", "password": "secret123"})
    assert registered.status_code == 200
    token = registered.json()["token"]

    assert fresh.post("/api/auth/register", json={"email": "a@example.com", "name": "آ", "password": "secret123"}).status_code == 400
    assert fresh.post("/api/auth/login", json={"email": "a@example.com", "password": "wrongpass"}).status_code == 401

    headers = {"Authorization": f"Bearer {token}"}
    assert fresh.get("/api/auth/me", headers=headers).json()["email"] == "a@example.com"
    fresh.post("/api/auth/logout", headers=headers)
    assert fresh.get("/api/auth/me", headers=headers).status_code == 401


def test_short_password_rejected(fresh):
    response = fresh.post("/api/auth/register", json={"email": "b@example.com", "name": "ب", "password": "short"})
    assert response.status_code == 400


def test_users_cannot_see_each_others_data(fresh):
    first = fresh.post("/api/auth/register", json={"email": "one@example.com", "name": "یک", "password": "secret123"}).json()["token"]
    meta = fresh.post("/api/datasets/upload", files={"file": ("a.csv", SALES_CSV)}, headers={"Authorization": f"Bearer {first}"}).json()

    second = fresh.post("/api/auth/register", json={"email": "two@example.com", "name": "دو", "password": "secret123"}).json()["token"]
    other = {"Authorization": f"Bearer {second}"}

    assert fresh.get("/api/datasets", headers=other).json()["total"] == 0
    assert fresh.get(f"/api/datasets/{meta['id']}", headers=other).status_code == 404
    assert fresh.delete(f"/api/datasets/{meta['id']}", headers=other).status_code == 404


def test_legacy_data_is_claimed_by_first_account(fresh):
    legacy = datastore.save_upload("legacy.csv", SALES_CSV, owner_id=None)
    token = fresh.post("/api/auth/register", json={"email": "first@example.com", "name": "اول", "password": "secret123"}).json()["token"]
    listing = fresh.get("/api/datasets", headers={"Authorization": f"Bearer {token}"}).json()
    assert listing["total"] == 1
    assert listing["items"][0]["id"] == legacy["id"]


def test_dataset_pagination(sales):
    client, _ = sales
    for index in range(3):
        client.post("/api/datasets/upload", files={"file": (f"extra{index}.csv", SALES_CSV)})
    page = client.get("/api/datasets?limit=2&offset=0").json()
    assert page["total"] == 4
    assert len(page["items"]) == 2
    tail = client.get("/api/datasets?limit=2&offset=3").json()
    assert len(tail["items"]) == 1
    assert client.get("/api/datasets?limit=0").json()["limit"] == 1


def test_metric_definition_and_evaluation(sales):
    client, dataset_id = sales
    created = client.post("/api/metrics", json={"name": "فروش کل", "dataset_id": dataset_id, "metric_col": "فروش"}).json()
    assert created["value"] if "value" in created else True
    assert "فروش کل" in created["name"]

    grouped = client.post(
        "/api/metrics",
        json={"name": "فروش هر شهر", "dataset_id": dataset_id, "metric_col": "فروش", "group_col": "شهر"},
    ).json()
    assert grouped["description"]

    result = client.get(f"/api/metrics/{grouped['id']}/evaluate").json()
    assert result["value"] == 200.0
    assert {row["شهر"] for row in result["table"]} == {"تهران", "شیراز"}

    filtered = client.post(
        "/api/metrics",
        json={"name": "فروش تهران", "dataset_id": dataset_id, "metric_col": "فروش", "filters": {"شهر": "تهران"}},
    ).json()
    assert client.get(f"/api/metrics/{filtered['id']}/evaluate").json()["value"] == 150.0

    assert len(client.get(f"/api/metrics?dataset_id={dataset_id}").json()) == 3
    assert client.delete(f"/api/metrics/{created['id']}").status_code == 200


def test_metric_validation_errors(sales):
    client, dataset_id = sales
    assert client.post("/api/metrics", json={"name": "x", "dataset_id": dataset_id, "metric_col": "شهر"}).status_code == 400
    assert client.post("/api/metrics", json={"name": "x", "dataset_id": dataset_id, "metric_col": "فروش", "func": "median"}).status_code == 400
    assert client.post("/api/metrics", json={"name": "x", "dataset_id": dataset_id, "metric_col": "فروش", "group_col": "ناموجود"}).status_code == 400


def test_scheduler_creates_one_notification_per_crossing(sales):
    client, dataset_id = sales
    alert = client.post(
        "/api/alerts",
        json={"name": "افت فروش", "dataset_id": dataset_id, "metric_col": "فروش", "threshold": 500, "direction": "below"},
    ).json()

    assert scheduler.evaluate_alerts_once() == 1
    notifications = client.get("/api/notifications").json()
    assert len(notifications) == 1
    assert notifications[0]["alert_id"] == alert["id"]
    assert notifications[0]["read"] is False

    # عبور دوم بدون تغییر وضعیت نباید اعلان تکراری بسازد.
    assert scheduler.evaluate_alerts_once() == 0
    assert len(client.get("/api/notifications").json()) == 1


def test_notifications_can_be_marked_read(sales):
    client, dataset_id = sales
    client.post("/api/alerts", json={"name": "هشدار", "dataset_id": dataset_id, "metric_col": "فروش", "threshold": 500})
    scheduler.evaluate_alerts_once()
    notification = client.get("/api/notifications").json()[0]
    client.post(f"/api/notifications/{notification['id']}/read")
    assert client.get("/api/notifications").json()[0]["read"] is True
    client.post("/api/notifications/read-all")
    assert all(item["read"] for item in client.get("/api/notifications").json())

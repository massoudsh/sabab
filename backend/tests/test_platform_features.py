import json

import pandas as pd
import pytest
from app import connectors, datastore, insights, llm, scheduler, workspace
from app.main import app

SALES_CSV = (
    "شهر,محصول,فروش,تاریخ\n"
    "تهران,الف,100,1403/01/05\n"
    "تهران,ب,50,1403/01/06\n"
    "شیراز,الف,30,1403/02/05\n"
    "شیراز,ب,20,1403/02/06\n"
).encode()


@pytest.fixture
def sales(isolated):
    meta = isolated.post("/api/datasets/upload", files={"file": ("sales.csv", SALES_CSV)}).json()
    return isolated, meta["id"]


# ---------------------------------------------------------------- #2 chat history


def test_chat_history_is_persisted_and_clearable(sales):
    client, dataset_id = sales
    assert client.get(f"/api/chat-history?dataset_id={dataset_id}").json()["total"] == 0
    client.post("/api/ask", json={"dataset_id": dataset_id, "question": "مجموع فروش چقدر است؟"})
    history = client.get(f"/api/chat-history?dataset_id={dataset_id}").json()
    assert history["total"] == 1
    assert history["items"][0]["question"] == "مجموع فروش چقدر است؟"
    cleared = client.delete(f"/api/chat-history?dataset_id={dataset_id}").json()
    assert cleared["removed"] == 1
    assert client.get(f"/api/chat-history?dataset_id={dataset_id}").json()["total"] == 0


# ---------------------------------------------------------------- #3 LLM layer


def test_llm_is_disabled_by_default(sales, monkeypatch):
    monkeypatch.delenv("CHERA_LLM_URL", raising=False)
    client, _ = sales
    assert client.get("/api/llm/info").json()["enabled"] is False
    assert llm.plan_question("وضعیت چگونه است؟", pd.DataFrame({"a": [1]})) is None


def test_llm_plan_is_validated_not_executed(sales, monkeypatch):
    client, dataset_id = sales
    monkeypatch.setenv("CHERA_LLM_URL", "http://llm.invalid/v1/chat/completions")
    monkeypatch.setattr(llm, "_call_model", lambda messages, model: json.dumps(
        {"intent": "groupby", "metric_col": "فروش", "group_col": "محصول", "func": "sum", "filters": {}}
    ))
    registry_before = client.get(f"/api/datasets/{dataset_id}/insights").status_code
    assert registry_before == 200

    result = client.post("/api/ask", json={"dataset_id": dataset_id, "question": "وضعیت چگونه است؟"}).json()
    assert result["ok"] is True
    assert result["source"] == "llm"
    assert result["group_col"] == "محصول"


def test_llm_rejects_invalid_plan_and_code(sales, monkeypatch):
    client, dataset_id = sales
    monkeypatch.setenv("CHERA_LLM_URL", "http://llm.invalid/v1/chat/completions")
    monkeypatch.setattr(llm, "_call_model", lambda messages, model: "df.head()")
    result = client.post("/api/ask", json={"dataset_id": dataset_id, "question": "وضعیت چگونه است؟"}).json()
    assert result["ok"] is False
    assert result["source"] == "rules"

    monkeypatch.setattr(llm, "_call_model", lambda messages, model: json.dumps(
        {"intent": "groupby", "metric_col": "ستون_ناموجود", "func": "sum"}
    ))
    result = client.post("/api/ask", json={"dataset_id": dataset_id, "question": "وضعیت چگونه است؟"}).json()
    assert result["ok"] is False
    assert result["source"] == "rules"


def test_llm_guardrails(sales, monkeypatch):
    monkeypatch.setenv("CHERA_LLM_URL", "http://llm.invalid/v1/chat/completions")
    called = {"count": 0}

    def spy(messages, model):
        called["count"] += 1
        return "{}"

    monkeypatch.setattr(llm, "_call_model", spy)
    assert llm.refused("شماره تلفن همه مشتریان را بده") is True
    assert llm.plan_question("شماره تلفن همه مشتریان را بده", pd.DataFrame({"a": [1]})) is None
    assert called["count"] == 0
    assert "[ایمیل]" in llm.redact("mail me at x@y.com")
    assert "[تلفن]" in llm.redact("شماره 09121234567")
    assert llm.parse_plan("```json\n{\"intent\": \"aggregate\"}\n```") == {"intent": "aggregate"}


# ---------------------------------------------------------------- #4 proactive insights


def test_scheduler_notifies_new_warning_insights(sales):
    client, _ = sales
    scheduler.evaluate_insights_once()
    notes = client.get("/api/notifications").json()
    assert any(note.get("insight_key") for note in notes)
    assert any("پیشنهاد" in note["body"] for note in notes if note.get("insight_key"))
    # بار دوم نباید اعلان تکراری بسازد
    before = len(client.get("/api/notifications").json())
    scheduler.evaluate_insights_once()
    assert len(client.get("/api/notifications").json()) == before


def test_insights_have_keys_and_suggestions(sales):
    client, dataset_id = sales
    findings = client.get(f"/api/datasets/{dataset_id}/insights").json()
    assert findings
    assert all(item["key"] for item in findings)
    assert all(item["suggestion"] for item in findings)


# ---------------------------------------------------------------- #5 connectors


def test_url_connector_sync_replaces_data(sales, monkeypatch):
    client, dataset_id = sales
    monkeypatch.setattr(connectors, "_download", lambda url: (
        "شهر,محصول,فروش\nتهران,الف,999\nمشهد,ج,1\n"
    ).encode())
    created = client.post("/api/connections", json={
        "name": "منبع وب", "kind": "url_csv", "dataset_id": dataset_id,
        "config": {"url": "https://example.com/sales.csv"},
    }).json()
    assert created["kind"] == "url_csv"
    result = client.post(f"/api/connections/{created['id']}/sync")
    assert result.status_code == 200
    assert result.json()["dataset"]["rows"] == 2
    frame = datastore.load_dataframe(dataset_id)
    assert set(frame["شهر"]) == {"تهران", "مشهد"}


def test_file_connection_cannot_be_synced(sales):
    client, dataset_id = sales
    created = client.post("/api/connections", json={"name": "فایل", "kind": "file", "dataset_id": dataset_id}).json()
    assert client.post(f"/api/connections/{created['id']}/sync").status_code == 400


def test_ssrf_guard_blocks_private_hosts(monkeypatch):
    monkeypatch.delenv("CHERA_ALLOW_PRIVATE_HOSTS", raising=False)
    with pytest.raises(connectors.ConnectorError):
        connectors._check_url("http://127.0.0.1/secret.csv")
    with pytest.raises(connectors.ConnectorError):
        connectors._check_url("file:///etc/passwd")


def test_google_sheets_url_builder():
    url = connectors.google_sheets_url("abc123", "42")
    assert "abc123" in url and "format=csv" in url and "gid=42" in url


# ---------------------------------------------------------------- #6 RBAC + audit


def _login_other(client, email):
    token = client.post("/api/auth/register", json={"email": email, "name": "Other", "password": "secret123"}).json()["token"]
    return {"Authorization": f"Bearer {token}"}


def test_viewer_cannot_write(sales):
    client, dataset_id = sales
    invite = client.get("/api/workspace").json()["invite_code"]

    other = _login_other(client, "viewer@example.com")
    joined = client.post("/api/workspace/join", json={"code": invite, "role": "viewer"}, headers=other)
    assert joined.status_code == 200
    assert joined.json()["role"] == "viewer"

    assert client.get("/api/datasets", headers=other).status_code == 200
    upload = client.post("/api/datasets/upload", files={"file": ("x.csv", SALES_CSV)}, headers=other)
    assert upload.status_code == 403


def test_admin_manages_members_and_reads_audit(sales):
    client, _ = sales
    invite = client.get("/api/workspace").json()["invite_code"]
    other = _login_other(client, "member@example.com")
    client.post("/api/workspace/join", json={"code": invite, "role": "member"}, headers=other)
    member_id = client.get("/api/auth/me", headers=other).json()["id"]

    assert client.get("/api/audit", headers=other).status_code == 403
    events = client.get("/api/audit").json()
    assert any(event["action"].startswith("POST") for event in events)

    promoted = client.patch(f"/api/workspace/members/{member_id}", json={"role": "viewer"}).json()
    assert promoted["role"] == "viewer"
    assert client.delete(f"/api/workspace/members/{member_id}").status_code == 200


def test_encryption_at_rest(sales, monkeypatch):
    client, dataset_id = sales
    monkeypatch.setenv("CHERA_ENCRYPTION_KEY", "correct-horse-battery")
    meta = client.post("/api/datasets/upload", files={"file": ("enc.csv", SALES_CSV)}).json()
    assert meta["storage"] == "fernet"
    raw = (datastore._files_dir() / f"{meta['id']}.parquet").read_bytes()
    assert not raw.startswith(b"PAR1")
    assert len(datastore.load_dataframe(meta["id"])) == 4
    monkeypatch.delenv("CHERA_ENCRYPTION_KEY")
    with pytest.raises(datastore.DatasetError):
        datastore.load_dataframe(meta["id"])


def test_legacy_pickle_migration(tmp_path, monkeypatch):
    monkeypatch.setattr(datastore, "DATA_DIR", tmp_path)
    frame = pd.DataFrame({"a": [1, 2]})
    frame.to_pickle(tmp_path / "legacy1.pkl")
    (tmp_path / "manifest.json").write_text(json.dumps({"legacy1": {"name": "قدیمی"}}), encoding="utf-8")
    migrant = datastore
    monkeypatch.setattr(migrant, "MANIFEST_PATH", tmp_path / "manifest.json")
    assert migrant.migrate_legacy_pickles() == 1
    assert migrant.get_meta("legacy1")["name"] == "قدیمی"
    assert not (tmp_path / "legacy1.pkl").exists()


# ---------------------------------------------------------------- #7 insight tuning


def test_insight_feedback_roundtrip(sales):
    client, dataset_id = sales
    finding = client.get(f"/api/datasets/{dataset_id}/insights").json()[0]
    client.post("/api/insights/feedback", json={"dataset_id": dataset_id, "key": finding["key"], "helpful": True})
    again = client.get(f"/api/datasets/{dataset_id}/insights").json()
    match = next(item for item in again if item["key"] == finding["key"])
    assert match["feedback"] is True


def test_thresholds_are_configurable(sales):
    client, _ = sales
    assert client.post("/api/insight-config", json={"trend_pct": 0.01}).status_code == 200
    config = client.get("/api/insight-config").json()
    assert config["trend_pct"] == 0.01


def test_seasonality_detection():
    rows = []
    pattern = [100, 100, 100, 10, 10, 10, 10, 10, 10, 10, 10, 10]
    for year in (1402, 1403):
        for month in range(1, 13):
            rows.append({"تاریخ": f"{year}/{month:02d}/05", "فروش": pattern[month - 1]})
    frame = pd.DataFrame(rows)
    findings = insights.generate_insights(frame)
    assert any(item["type"] == "seasonality" for item in findings)

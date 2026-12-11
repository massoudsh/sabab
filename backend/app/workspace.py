from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from .datastore import DATA_DIR
from .storage import atomic_json, locked

STORE_PATH = DATA_DIR / "workspace.json"

# users/sessions/workspaces/audit/insight_state رکوردهای مشترک یا سیستمی‌اند
# و فیلتر مالکیت روی آن‌ها اعمال نمی‌شود.
KINDS = (
    "users",
    "sessions",
    "workspaces",
    "connections",
    "dashboards",
    "alerts",
    "comments",
    "saved_questions",
    "kpi_targets",
    "metrics",
    "notifications",
    "chat_history",
    "insight_feedback",
    "insight_configs",
    "llm_traces",
    "insight_state",
    "audit",
)

SYSTEM_KINDS = ("users", "sessions", "workspaces", "audit", "insight_state")
OWNED_KINDS = tuple(kind for kind in KINDS if kind not in SYSTEM_KINDS)


def _load() -> dict[str, list[dict[str, Any]]]:
    if not STORE_PATH.exists():
        return {key: [] for key in KINDS}
    with STORE_PATH.open("r", encoding="utf-8") as file:
        data = json.load(file)
    return {key: data.get(key, []) for key in KINDS}


def list_records(kind: str, owner_id: str | None = None) -> list[dict[str, Any]]:
    records = _load()[kind]
    if owner_id is None or kind not in OWNED_KINDS:
        return records
    return [record for record in records if record.get("owner_id") == owner_id]


def get_record(kind: str, record_id: str) -> dict[str, Any] | None:
    return next((record for record in _load()[kind] if record["id"] == record_id), None)


def find_record(kind: str, predicate: Callable[[dict[str, Any]], bool]) -> dict[str, Any] | None:
    return next((record for record in _load()[kind] if predicate(record)), None)


def add_record(kind: str, payload: dict[str, Any]) -> dict[str, Any]:
    with locked(STORE_PATH):
        data = _load()
        record = {**payload, "id": uuid.uuid4().hex[:12], "created_at": datetime.now(UTC).isoformat()}
        data[kind].insert(0, record)
        atomic_json(STORE_PATH, data)
        return record


def update_record(kind: str, record_id: str, updates: dict[str, Any]) -> dict[str, Any] | None:
    with locked(STORE_PATH):
        data = _load()
        for record in data[kind]:
            if record["id"] == record_id:
                record.update(updates)
                atomic_json(STORE_PATH, data)
                return record
    return None


def delete_record(kind: str, record_id: str) -> bool:
    with locked(STORE_PATH):
        data = _load()
        original = len(data[kind])
        data[kind] = [record for record in data[kind] if record["id"] != record_id]
        if len(data[kind]) == original:
            return False
        atomic_json(STORE_PATH, data)
        return True


def delete_dataset_records(dataset_id: str) -> dict[str, int]:
    with locked(STORE_PATH):
        data = _load()
        removed = {}
        for kind in OWNED_KINDS:
            original = len(data[kind])
            data[kind] = [record for record in data[kind] if record.get("dataset_id") != dataset_id]
            removed[kind] = original - len(data[kind])
        atomic_json(STORE_PATH, data)
        return removed


def claim_legacy_records(owner_id: str) -> int:
    """رکوردهای بدون مالک (پیش از فعال‌شدن احراز هویت) را به یک کاربر می‌سپارد."""
    with locked(STORE_PATH):
        data = _load()
        claimed = 0
        for kind in OWNED_KINDS:
            for record in data[kind]:
                if not record.get("owner_id"):
                    record["owner_id"] = owner_id
                    record.setdefault("workspace_id", owner_id)
                    claimed += 1
        if claimed:
            atomic_json(STORE_PATH, data)
        return claimed

"""Audit log: ثبت اینکه چه کسی چه کاری روی کدام داده انجام داد.

برای انطباق سازمانی لازم است بدانیم چه کسی چه سؤالی از چه دیتاستی پرسیده یا
چه چیزی را تغییر داده. رکوردها در فضای کاری ذخیره می‌شوند و فقط مدیر فضای
کاری می‌تواند آن‌ها را ببیند. برای جلوگیری از رشد بی‌پایان، آخرین MAX_EVENTS
رویداد نگه داشته می‌شود.
"""
from __future__ import annotations

import logging
from datetime import UTC, datetime

from . import workspace

MAX_EVENTS = 5000
log = logging.getLogger(__name__)

# مسیرهایی که خود audit را می‌نویسند و نباید دوباره ثبvت شوند.
SKIP_ACTIONS = {"audit.list"}


def record(user: dict | None, action: str, target: str | None = None, status: int | None = None, meta: dict | None = None) -> None:
    if action in SKIP_ACTIONS:
        return
    try:
        workspace.add_record(
            "audit",
            {
                "user_id": (user or {}).get("id"),
                "workspace_id": (user or {}).get("workspace_id"),
                "action": action,
                "target": target,
                "status": status,
                "meta": meta or {},
                "at": datetime.now(UTC).isoformat(),
            },
        )
        _trim()
    except Exception:  # noqa: BLE001 - خطای audit نباید درخواست اصلی را بشکند
        log.exception("failed to write audit event")


def _trim() -> None:
    events = workspace.list_records("audit")
    if len(events) <= MAX_EVENTS:
        return
    # list_records جدیدترین‌ها را اول برمی‌گرداند؛ قدیمی‌ترها در انتها هستند.
    for stale in events[MAX_EVENTS:]:
        workspace.delete_record("audit", stale["id"])


def list_events(workspace_id: str, limit: int = 200) -> list[dict]:
    events = [event for event in workspace.list_records("audit") if event.get("workspace_id") == workspace_id]
    return events[: max(1, min(limit, 1000))]

"""زمان‌بند پس‌زمینه برای ارزیابی دوره‌ای هشدارها و ساخت اعلان.

هشدارها پیش از این فقط هنگام باز کردن صفحه محاسبه می‌شدند، بنابراین عبور از
آستانه در ساعات بی‌کاری دیده نمی‌شد. این ماژول در یک ترد daemon هر چند دقیقه
هشدارها را ارزیابی می‌کند و برای هر عبورِ تازه یک اعلان می‌سازد (لبه‌محور، نه
تکرار در هر دور).
"""
from __future__ import annotations

import logging
import os
import threading
import time

from . import analytics, datastore, workspace

log = logging.getLogger(__name__)

DEFAULT_INTERVAL = int(os.environ.get("CHERA_ALERT_INTERVAL", "300"))
_started = False
_stop = threading.Event()


def evaluate_alerts_once() -> int:
    """یک دور ارزیابی؛ تعداد اعلان‌های تازهٔ ساخته‌شده را برمی‌گرداند."""
    created = 0
    for alert in workspace.list_records("alerts"):
        owner_id = alert.get("owner_id")
        try:
            df = datastore.load_dataframe(alert["dataset_id"])
            value = analytics.aggregate_column(df, alert["metric_col"], "mean")
        except (KeyError, datastore.DatasetError):
            continue
        if value is None:
            continue

        triggered = (value < alert["threshold"]) if alert["direction"] == "below" else (value > alert["threshold"])
        was_notified = bool(alert.get("notified"))

        if triggered and not was_notified:
            workspace.add_record(
                "notifications",
                {
                    "owner_id": owner_id,
                    "alert_id": alert["id"],
                    "dataset_id": alert["dataset_id"],
                    "title": alert.get("name") or alert["metric_col"],
                    "body": f"میانگین «{alert['metric_col']}» به {analytics._fmt(value)} رسید و از آستانهٔ {analytics._fmt(alert['threshold'])} گذشت.",
                    "severity": "warning",
                    "read": False,
                },
            )
            workspace.update_record("alerts", alert["id"], {"notified": True})
            created += 1
        elif not triggered and was_notified:
            workspace.update_record("alerts", alert["id"], {"notified": False})
    return created


def _loop(interval: int) -> None:
    while not _stop.wait(interval):
        try:
            evaluate_alerts_once()
        except Exception:  # noqa: BLE001 - یک دور ناموفق نباید ترد را بکشد
            log.exception("alert evaluation failed")


def start(interval: int | None = None) -> None:
    global _started
    if _started:
        return
    _started = True
    seconds = interval or DEFAULT_INTERVAL
    if seconds <= 0:
        return
    threading.Thread(target=_loop, args=(seconds,), daemon=True, name="chera-alert-scheduler").start()


def stop() -> None:
    _stop.set()

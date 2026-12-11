"""زمان‌بند پس‌زمینه: ارزیابی هشدارها و بینش‌های پیش‌فعال.

هر چند دقیقه:
1. هشدارهای آستانه‌ای ارزیابی می‌شوند و برای هر عبورِ تازه یک اعلان ساخته
   می‌شود (لبه‌محور، نه تکرار در هر دور).
2. در بازه‌های کمتر، موتور بینش روی دیتاست‌ها اجرا می‌شود و برای یافته‌های
   هشداردهندهٔ **جدید** (که قبلاً دیده نشده‌اند) اعلان همراه «پیشنهاد اقدام»
   ساخته می‌شود. بنابراین افت ناگهانی داده حتی وقتی کسی صفحه را باز نکرده
   دیده می‌شود.
"""
from __future__ import annotations

import logging
import os
import threading

from . import analytics, datastore, insights, workspace

log = logging.getLogger(__name__)

DEFAULT_INTERVAL = int(os.environ.get("CHERA_ALERT_INTERVAL", "300"))
INSIGHT_EVERY = int(os.environ.get("CHERA_INSIGHT_EVERY", "4"))
INSIGHT_SEVERITIES = ("warning", "critical")

_started = False
_stop = threading.Event()
_cycles = 0


def _workspace_config(workspace_id: str | None) -> dict:
    if not workspace_id:
        return {}
    record = next((item for item in workspace.list_records("insight_configs") if item.get("workspace_id") == workspace_id), None)
    return (record or {}).get("config") or {}


def _notify(workspace_id: str | None, dataset_id: str, title: str, body: str, severity: str, **extra) -> int:
    """اعلان را برای همهٔ اعضای فضای کاری می‌سازد."""
    recipients = [user for user in workspace.list_records("users") if (user.get("workspace_id") or user["id"]) == workspace_id]
    if not recipients and workspace_id:
        recipients = [{"id": workspace_id, "workspace_id": workspace_id}]
    for user in recipients:
        workspace.add_record(
            "notifications",
            {
                "owner_id": user["id"],
                "workspace_id": workspace_id,
                "dataset_id": dataset_id,
                "title": title,
                "body": body,
                "severity": severity,
                "read": False,
                **extra,
            },
        )
    return len(recipients)


def evaluate_alerts_once() -> int:
    """یک دور ارزیابی هشدارهای آستانه‌ای؛ تعداد اعلان‌های تازه."""
    created = 0
    for alert in workspace.list_records("alerts"):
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
            created += _notify(
                alert.get("workspace_id"),
                alert["dataset_id"],
                alert.get("name") or alert["metric_col"],
                f"میانگین «{alert['metric_col']}» به {analytics._fmt(value)} رسید و از آستانهٔ {analytics._fmt(alert['threshold'])} گذشت.",
                "warning",
                alert_id=alert["id"],
            )
            workspace.update_record("alerts", alert["id"], {"notified": True})
        elif not triggered and was_notified:
            workspace.update_record("alerts", alert["id"], {"notified": False})
    return created


def evaluate_insights_once() -> int:
    """اجرای موتور بینش روی همهٔ دیتاست‌ها و اعلان یافته‌های هشداردهندهٔ تازه."""
    created = 0
    for meta in datastore.list_datasets():
        dataset_id = meta["id"]
        workspace_id = meta.get("workspace_id") or meta.get("owner_id")
        try:
            df = datastore.load_dataframe(dataset_id)
            findings = insights.generate_insights(df, _workspace_config(workspace_id))
        except Exception:  # noqa: BLE001
            log.exception("insight evaluation failed for %s", dataset_id)
            continue

        seen = {
            state["key"]
            for state in workspace.list_records("insight_state")
            if state.get("dataset_id") == dataset_id
        }
        for finding in findings:
            if finding.get("severity") not in INSIGHT_SEVERITIES or finding["key"] in seen:
                continue
            workspace.add_record(
                "insight_state",
                {"dataset_id": dataset_id, "workspace_id": workspace_id, "key": finding["key"], "severity": finding["severity"]},
            )
            created += _notify(
                workspace_id,
                dataset_id,
                f"یافتهٔ تازه: {meta['name']}",
                f"{finding['narrative']} پیشنهاد: {finding.get('suggestion', '')}".strip(),
                finding["severity"],
                insight_key=finding["key"],
            )
    return created


def run_once() -> int:
    global _cycles
    created = evaluate_alerts_once()
    _cycles += 1
    if INSIGHT_EVERY > 0 and _cycles % INSIGHT_EVERY == 0:
        created += evaluate_insights_once()
    return created


def _loop(interval: int) -> None:
    while not _stop.wait(interval):
        try:
            run_once()
        except Exception:  # noqa: BLE001
            log.exception("scheduler cycle failed")


def start(interval: int | None = None) -> None:
    global _started
    if _started:
        return
    _started = True
    seconds = interval or DEFAULT_INTERVAL
    if seconds <= 0:
        return
    threading.Thread(target=_loop, args=(seconds,), daemon=True, name="chera-scheduler").start()


def stop() -> None:
    _stop.set()


def reset_for_tests() -> None:
    global _started, _cycles
    _started = False
    _cycles = 0
    _stop.clear()

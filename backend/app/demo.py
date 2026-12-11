"""حالت نمایشی: ورود خودکار، دادهٔ نمونهٔ ساختگی و دسترسی کامل برای بازدید.

حالت نمایشی فقط با متغیر محیطی ``CHERA_DEMO=1`` فعال می‌شود و پیش‌فرض خاموش است.
در این حالت یک حساب نمایشی ساخته می‌شود که همهٔ بازدیدکنندگان از آن استفاده
می‌کنند؛ نوشتن مجاز است و داده‌ها بین بازدیدکنندگان مشترک‌اند. برای استقرار
عمومی این حالت را هرگز روشن نکنید.
"""
from __future__ import annotations

import os
import random
import secrets
from datetime import UTC, datetime

import pandas as pd

from . import auth, datastore, workspace

DEMO_EMAIL = "demo@chera.local"
DEMO_NAME = "حساب نمایشی"
DEMO_PASSWORD = secrets.token_urlsafe(24)
DEMO_DATASET_NAME = "فروش نمایشی ۱۴۰۳.csv"
DEMO_MARKER = "demo"

PRODUCTS = ["لپ‌تاپ", "گوشی", "هدفون", "مانیتور", "کیبورد"]
CHANNELS = ["فروشگاه", "آنلاین", "نمایندگی"]
CITIES = ["تهران", "اصفهان", "شیراز", "مشهد", "تبریز"]

# قیمت واحد تقریبی هر محصول (تومان) برای ساخت مبالغ واقع‌گرایانه.
UNIT_PRICE = {"لپ‌تاپ": 42_000_000, "گوشی": 24_000_000, "هدفون": 3_500_000, "مانیتور": 9_000_000, "کیبورد": 1_800_000}


def enabled() -> bool:
    return os.environ.get("CHERA_DEMO", "").strip().lower() in {"1", "true", "yes", "on"}


def _now() -> str:
    return datetime.now(UTC).isoformat()


def demo_user() -> dict:
    """کاربر نمایشی را برمی‌گرداند و در صورت نبود می‌سازد."""
    user = workspace.find_record("users", lambda item: item["email"] == DEMO_EMAIL)
    if user:
        return user
    user, _ = auth.register(DEMO_EMAIL, DEMO_NAME, DEMO_PASSWORD)
    workspace.update_record("users", user["id"], {"demo": True})
    return workspace.get_record("users", user["id"]) or user


def public_demo_user() -> dict:
    return auth.public_user(demo_user())


def _build_frame(seed: int = 1403) -> pd.DataFrame:
    """دیتاست فروش ساختگی با روند نزولی در ماه‌های آخر و تمرکز روی یک کانال.

    روند نزولی تضمین می‌کند موتور بینش و پرسش «چرا فروش افت کرد» یافتهٔ واقعی
    داشته باشد؛ اعداد کاملاً ساختگی‌اند.
    """
    rng = random.Random(seed)
    rows = []
    for month in range(1, 13):
        # ماه‌های انتهایی به‌تدریج کم‌فروش‌تر می‌شوند تا افت قابل تشخیص باشد.
        seasonal = 1.0 - (month - 1) * 0.035
        for week in (5, 12, 19, 26):
            for product in PRODUCTS:
                channel = rng.choices(CHANNELS, weights=[45, 40, 15])[0]
                city = rng.choices(CITIES, weights=[40, 18, 16, 15, 11])[0]
                quantity = max(1, int(rng.gauss(18, 6) * seasonal))
                unit = UNIT_PRICE[product]
                sales = quantity * unit
                cost = int(sales * rng.uniform(0.55, 0.72))
                rows.append(
                    {
                        "تاریخ": f"1403/{month:02d}/{week:02d}",
                        "شهر": city,
                        "کانال": channel,
                        "محصول": product,
                        "تعداد": quantity,
                        "فروش": sales,
                        "هزینه": cost,
                    }
                )
    return pd.DataFrame(rows)


def _seed_records(user_id: str, workspace_id: str) -> None:
    dataset = datastore.save_upload(
        DEMO_DATASET_NAME,
        _build_frame().to_csv(index=False).encode("utf-8"),
        owner_id=user_id,
        workspace_id=workspace_id,
    )
    dataset_id = dataset["id"]

    base = {"owner_id": user_id, "workspace_id": workspace_id, "demo": True}
    workspace.add_record("connections", {**base, "name": "فایل فروش نمایشی", "kind": "file", "dataset_id": dataset_id})
    workspace.add_record("dashboards", {**base, "name": "داشبورد فروش", "dataset_id": dataset_id, "widgets": ["overview", "insights", "forecast"]})
    workspace.add_record("metrics", {**base, "name": "فروش کل", "dataset_id": dataset_id, "metric_col": "فروش", "func": "sum", "group_col": None, "filters": {}})
    workspace.add_record("metrics", {**base, "name": "فروش هر شهر", "dataset_id": dataset_id, "metric_col": "فروش", "func": "sum", "group_col": "شهر", "filters": {}})
    workspace.add_record("metrics", {**base, "name": "سود ناخالص", "dataset_id": dataset_id, "metric_col": "هزینه", "func": "sum", "group_col": "کانال", "filters": {}})
    workspace.add_record("kpi_targets", {**base, "dataset_id": dataset_id, "metric_col": "فروش", "target": 900_000_000_000.0, "direction": "at_least"})
    workspace.add_record("alerts", {**base, "name": "افت میانگین فروش", "dataset_id": dataset_id, "metric_col": "فروش", "threshold": 900_000_000.0, "direction": "below", "notified": False})
    workspace.add_record("saved_questions", {**base, "dataset_id": dataset_id, "question": "چرا فروش افت کرد؟"})
    workspace.add_record("saved_questions", {**base, "dataset_id": dataset_id, "question": "فروش به تفکیک محصول چقدر است؟"})
    workspace.add_record("comments", {**base, "dataset_id": dataset_id, "author": DEMO_NAME, "body": "این داده ساختگی است و فقط برای نمایش قابلیت‌ها ساخته شده."})
    workspace.add_record(
        "notifications",
        {
            **base,
            "alert_id": "",
            "dataset_id": dataset_id,
            "title": "حالت نمایشی فعال است",
            "body": "داده‌های این فضای کاری ساختگی‌اند و بین همهٔ بازدیدکنندگان مشترک‌اند.",
            "severity": "info",
            "read": False,
        },
    )


def _clear(user_id: str, workspace_id: str) -> None:
    for dataset in datastore.list_datasets(workspace_id):
        try:
            datastore.delete_dataset(dataset["id"])
        except datastore.DatasetError:
            continue
        workspace.delete_dataset_records(dataset["id"])
    for kind in workspace.OWNED_KINDS:
        for record in list(workspace.list_records(kind, user_id)):
            workspace.delete_record(kind, record["id"])


def seed(force: bool = False) -> bool:
    """دادهٔ نمایشی را می‌سازد. اگر دادهٔ نمایشی از قبل هست کاری نمی‌کند.

    با ``force=True`` دادهٔ قبلی حذف و از نو ساخته می‌شود.
    """
    if not enabled():
        return False
    user = demo_user()
    workspace_id = user.get("workspace_id") or user["id"]
    if not force and datastore.list_datasets(workspace_id):
        return False
    _clear(user["id"], workspace_id)
    _seed_records(user["id"], workspace_id)
    return True


def reset() -> bool:
    return seed(force=True)

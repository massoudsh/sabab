"""لایهٔ معنایی: تعریف‌های نام‌دارِ سنجه تا پاسخ‌ها تکرارپذیر بمانند.

هر تعریف مشخص می‌کند یک سنجه از کدام ستون، با کدام تابع تجمیع، روی کدام
بُعد گروه‌بندی و با کدام فیلترها محاسبه می‌شود. جایگزین محاسبهٔ موردی با نام
ستون خام است و اجازه می‌دهد هشدارها و اهداف KPI به یک تعریف پایدار ارجاع
بدهند.
"""
from __future__ import annotations

import pandas as pd

from . import analytics

SUPPORTED_FUNCS = ("sum", "mean", "max", "min", "count")


def validate(df: pd.DataFrame, definition: dict) -> None:
    """تعریف سنجه را در برابر دیتاست بررسی می‌کند و در صورت خطا ValueError می‌دهد."""
    metric_col = definition.get("metric_col")
    if metric_col not in df.columns:
        raise ValueError("ستون سنجه در این دیتاست وجود ندارد.")
    if definition.get("func", "sum") not in SUPPORTED_FUNCS:
        raise ValueError("تابع تجمیع پشتیبانی نمی‌شود.")
    if metric_col not in analytics.numeric_columns(df):
        raise ValueError("ستون سنجه باید عددی باشد.")
    group_col = definition.get("group_col")
    if group_col and group_col not in df.columns:
        raise ValueError("ستون گروه‌بندی در این دیتاست وجود ندارد.")


def evaluate(df: pd.DataFrame, definition: dict) -> dict:
    """مقدار سنجه را محاسبه می‌کند و در صورت وجود بُعد، جدول و نمودار هم می‌سازد."""
    metric_col = definition["metric_col"]
    func = definition.get("func", "sum")
    group_col = definition.get("group_col")
    filters = definition.get("filters") or {}

    scoped = analytics.apply_filters(df, filters)
    if scoped.empty:
        return {"ok": False, "reason": "هیچ ردیفی با این فیلترها پیدا نشد."}

    if not group_col:
        value = analytics.aggregate_column(scoped, metric_col, func)
        return {"ok": True, "value": value, "table": None, "chart": None}

    table = analytics.groupby_aggregate(scoped, metric_col, group_col, func)
    label = analytics.FA_FUNC_LABEL.get(func, func)
    return {
        "ok": True,
        "value": analytics.aggregate_column(scoped, metric_col, func),
        "table": table.to_dict(orient="records"),
        "chart": {
            "type": "bar",
            "labels": [str(value) for value in table[group_col].tolist()],
            "series": [{"name": label, "data": [float(value) for value in table[metric_col].tolist()]}],
        },
    }


def describe(definition: dict) -> str:
    """توضیح خوانای تعریف، برای نمایش در رابط کاربری."""
    label = analytics.FA_FUNC_LABEL.get(definition.get("func", "sum"), definition.get("func", "sum"))
    text = f"{label} «{definition['metric_col']}»"
    if definition.get("group_col"):
        text += f" به تفکیک «{definition['group_col']}»"
    filters = definition.get("filters") or {}
    if filters:
        text += " با فیلتر " + "، ".join(f"{col} = {value}" for col, value in filters.items())
    return text

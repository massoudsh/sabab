"""موتور بینش خودکار (Insight Engine).

بدون هیچ سؤالی، مستقیم روی دیتافریم اجرا می‌شود و مهم‌ترین یافته‌ها را پیدا
می‌کند: جهش/افت غیرعادی، تمرکز بیش‌ازحد یک دسته، دستهٔ دورافتاده، کیفیت داده و
الگوی فصلی. آستانه‌ها قابل‌تنظیم‌اند (per-workspace) و هر یافته یک ``key``
پایدار و یک «پیشنهاد اقدام» دارد تا کاربر بتواند دربارهٔ آن بازخورد بدهد.
"""
from __future__ import annotations

import hashlib

import pandas as pd

from . import analytics

MAX_NUMERIC_COLS = 5
MAX_CATEGORICAL_COLS = 5
MAX_INSIGHTS = 6

DEFAULT_CONFIG = {
    "trend_pct": 0.2,
    "concentration_pct": 0.5,
    "null_pct": 0.2,
    "outlier_z": 2.0,
    "seasonality": True,
    "max_insights": MAX_INSIGHTS,
}

SUGGESTIONS = {
    "trend": "دسته‌های مؤثر در این تغییر را به تفکیک کانال یا محصول بررسی کنید.",
    "concentration": "وابستگی به یک دسته بالاست؛ تنوع‌بخشی به کانال‌ها یا محصولات دیگر را بررسی کنید.",
    "outlier_group": "صحت داده‌های این گروه را بررسی کنید و علت تفاوت آن را پیدا کنید.",
    "data_quality": "مقادیر خالی این ستون را پاک‌سازی یا تکمیل کنید تا نتیجه‌ها دقیق‌تر شوند.",
    "seasonality": "موجودی، ظرفیت و کمپین‌ها را با این الگوی فصلی هم‌تراز کنید.",
}


def _config(config: dict | None) -> dict:
    merged = dict(DEFAULT_CONFIG)
    for key, value in (config or {}).items():
        if key in merged and value is not None:
            merged[key] = value
    return merged


def insight_key(kind: str, metric: str | None, group: str | None = None) -> str:
    raw = f"{kind}|{metric or ''}|{group or ''}".encode()
    return hashlib.sha1(raw).hexdigest()[:12]


def _finalize(insight: dict, feedback: dict | None) -> dict:
    key = insight["key"]
    insight["suggestion"] = SUGGESTIONS.get(insight["type"], "")
    insight["feedback"] = (feedback or {}).get(key)
    return insight


def generate_insights(df: pd.DataFrame, config: dict | None = None, feedback: dict | None = None) -> list[dict]:
    """مهم‌ترین یافته‌های خودکار روی یک دیتافریم را برمی‌گرداند."""
    if df.empty:
        return []
    cfg = _config(config)

    date_cols = analytics.detect_date_columns(df)
    numeric_cols = analytics.numeric_columns(df)[:MAX_NUMERIC_COLS]
    categorical_cols = analytics.categorical_columns(df, date_cols)[:MAX_CATEGORICAL_COLS]

    candidates: list[tuple[float, dict]] = []
    candidates += _trend_insights(df, numeric_cols, date_cols, cfg)
    candidates += _concentration_insights(df, numeric_cols, categorical_cols, cfg)
    candidates += _outlier_group_insights(df, numeric_cols, categorical_cols, cfg)
    candidates += _seasonality_insights(df, numeric_cols, date_cols, cfg)
    candidates += _data_quality_insights(df, cfg)

    candidates.sort(key=lambda pair: pair[0], reverse=True)
    limit = int(cfg.get("max_insights") or MAX_INSIGHTS)
    return [_finalize(insight, feedback) for _, insight in candidates[:limit]]


def _trend_insights(df, numeric_cols, date_cols, cfg) -> list[tuple[float, dict]]:
    if len(date_cols) != 1:
        return []
    threshold = float(cfg["trend_pct"])
    date_col = date_cols[0]
    out = []
    for metric_col in numeric_cols:
        try:
            result = analytics.trend_by_period(df, metric_col, date_col, "sum")
        except Exception:  # noqa: BLE001
            continue
        data = result["series"][0]["data"]
        if len(data) < 2:
            continue
        prev, curr = data[-2], data[-1]
        if prev == 0:
            continue
        pct = (curr - prev) / abs(prev)
        if abs(pct) < threshold:
            continue
        direction = "افت" if pct < 0 else "رشد"
        narrative = (
            f"«{metric_col}» در آخرین دوره ({result['labels'][-1]}) نسبت به دورهٔ قبل "
            f"({result['labels'][-2]}) {direction} {abs(pct) * 100:.0f}٪ داشته "
            f"(از {analytics._fmt(prev)} به {analytics._fmt(curr)})."
        )
        out.append((
            abs(pct),
            {
                "type": "trend",
                "severity": "warning" if abs(pct) >= threshold * 2 else "info",
                "metric_col": metric_col,
                "group_col": None,
                "key": insight_key("trend", metric_col),
                "narrative": narrative,
                "chart": result,
            },
        ))
    return out


def _concentration_insights(df, numeric_cols, categorical_cols, cfg) -> list[tuple[float, dict]]:
    threshold = float(cfg["concentration_pct"])
    out = []
    for metric_col in numeric_cols:
        for group_col in categorical_cols:
            try:
                grouped = analytics.groupby_aggregate(df, metric_col, group_col, "sum")
            except Exception:  # noqa: BLE001
                continue
            if grouped.empty or len(grouped) < 2:
                continue
            total = grouped[metric_col].sum()
            if total == 0:
                continue
            top = grouped.iloc[0]
            share = float(top[metric_col]) / float(total)
            if share < threshold:
                continue
            narrative = (
                f"«{top[group_col]}» به‌تنهایی {share * 100:.0f}٪ از مجموع «{metric_col}» "
                f"را به خود اختصاص داده — تمرکز بالا روی یک دسته، ریسک وابستگی را بررسی کن."
            )
            out.append((
                share,
                {
                    "type": "concentration",
                    "severity": "warning" if share >= 0.7 else "info",
                    "metric_col": metric_col,
                    "group_col": group_col,
                    "key": insight_key("concentration", metric_col, group_col),
                    "narrative": narrative,
                    "chart": {
                        "type": "bar",
                        "labels": [str(x) for x in grouped[group_col].tolist()],
                        "series": [{"name": metric_col, "data": [float(x) for x in grouped[metric_col].tolist()]}],
                    },
                },
            ))
    return out


def _outlier_group_insights(df, numeric_cols, categorical_cols, cfg) -> list[tuple[float, dict]]:
    threshold = float(cfg["outlier_z"])
    out = []
    for metric_col in numeric_cols:
        for group_col in categorical_cols:
            try:
                grouped = df.groupby(group_col, dropna=False)[metric_col].mean().dropna()
            except Exception:  # noqa: BLE001
                continue
            if len(grouped) < 3:
                continue
            mean = grouped.mean()
            std = grouped.std()
            if not std or pd.isna(std) or std == 0:
                continue
            z_scores = (grouped - mean) / std
            idx = z_scores.abs().idxmax()
            z = z_scores.loc[idx]
            if abs(z) < threshold:
                continue
            direction = "بالاتر" if z > 0 else "پایین‌تر"
            narrative = (
                f"میانگین «{metric_col}» برای «{idx}» به‌طور غیرعادی {direction} از بقیهٔ "
                f"دسته‌های «{group_col}» است ({analytics._fmt(float(grouped.loc[idx]))} در برابر "
                f"میانگین کلی {analytics._fmt(float(mean))})."
            )
            out.append((
                abs(float(z)),
                {
                    "type": "outlier_group",
                    "severity": "warning" if abs(z) >= threshold * 1.5 else "info",
                    "metric_col": metric_col,
                    "group_col": group_col,
                    "key": insight_key("outlier_group", metric_col, group_col),
                    "narrative": narrative,
                    "chart": None,
                },
            ))
    return out


def _seasonality_insights(df, numeric_cols, date_cols, cfg) -> list[tuple[float, dict]]:
    if not cfg.get("seasonality") or len(date_cols) != 1:
        return []
    date_col = date_cols[0]
    out = []
    for metric_col in numeric_cols:
        try:
            result = analytics.trend_by_period(df, metric_col, date_col, "sum")
        except Exception:  # noqa: BLE001
            continue
        labels = result["labels"]
        values = result["series"][0]["data"]
        if len(values) < 12:
            continue
        strength = 0.0
        if len(values) >= 24:
            corr = pd.Series(values, dtype=float).autocorr(lag=12)
            strength = float(corr) if pd.notna(corr) else 0.0
        months: dict[int, list[float]] = {}
        for label, value in zip(labels, values, strict=False):
            try:
                month = int(str(label).split("-")[1])
            except (IndexError, ValueError):
                continue
            months.setdefault(month, []).append(float(value))
        if len(months) < 12:
            continue
        means = {month: sum(vals) / len(vals) for month, vals in months.items()}
        average = sum(means.values()) / len(means)
        if average == 0:
            continue
        spread = (max(means.values()) - min(means.values())) / abs(average)
        if strength < 0.5 and spread < 0.5:
            continue
        peak = max(means, key=means.get)
        trough = min(means, key=means.get)
        narrative = (
            f"«{metric_col}» الگوی فصلی دارد: بیشترین مقدار در ماه {peak} و کمترین در ماه "
            f"{trough} است (اختلاف {spread * 100:.0f}٪ نسبت به میانگین)."
        )
        out.append((
            max(strength, min(spread, 0.9)),
            {
                "type": "seasonality",
                "severity": "info",
                "metric_col": metric_col,
                "group_col": None,
                "key": insight_key("seasonality", metric_col),
                "narrative": narrative,
                "chart": None,
            },
        ))
    return out


def _data_quality_insights(df, cfg) -> list[tuple[float, dict]]:
    threshold = float(cfg["null_pct"])
    out = []
    if len(df) == 0:
        return out
    for col in df.columns:
        missing_ratio = float(df[col].isna().mean())
        if missing_ratio < threshold:
            continue
        narrative = (
            f"ستون «{col}» حدود {missing_ratio * 100:.0f}٪ مقدار خالی دارد؛ نتایج تحلیل‌های "
            f"مرتبط با این ستون ممکن است دقیق نباشد."
        )
        out.append((
            missing_ratio * 0.5,
            {
                "type": "data_quality",
                "severity": "warning" if missing_ratio >= min(0.5, threshold * 2) else "info",
                "metric_col": col,
                "group_col": None,
                "key": insight_key("data_quality", col),
                "narrative": narrative,
                "chart": None,
            },
        ))
    return out

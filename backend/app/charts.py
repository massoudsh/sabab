"""ساخت دادهٔ نمودار بر اساس نوع ستون‌ها: دایره‌ای، میله‌ای، هیستوگرام و پراکندگی.

هر نمودار فقط از روی نوع داده انتخاب می‌شود، نه سلیقه:

- **دایره‌ای (pie)**: یک ستون دسته‌ای + یک ستون عددی با تعداد دستهٔ کم.
- **میله‌ای (bar)**: یک ستون دسته‌ای + یک ستون عددی (هر تعداد دسته).
- **هیستوگرام (histogram)**: توزیع یک ستون عددی.
- **پراکندگی (scatter)**: رابطهٔ دو ستون عددی.

خروجی همهٔ حالت‌ها همان ``VizData`` است تا فرانت‌اند یک رندر یکسان داشته باشد.
"""
from __future__ import annotations

import pandas as pd

from . import analytics

KINDS = ("pie", "bar", "histogram", "scatter")
AGG_FUNCS = ("sum", "mean", "count", "max", "min")
MAX_PIE_SLICES = 8
MAX_SCATTER_POINTS = 400
DEFAULT_BINS = 12


class ChartError(Exception):
    pass


def _agg(df: pd.DataFrame, metric: str, group: str, func: str) -> pd.DataFrame:
    if func not in AGG_FUNCS:
        raise ChartError("تابع تجمیع پشتیبانی نمی‌شود.")
    grouped = df.groupby(group, dropna=False)[metric].agg(func).reset_index()
    grouped.columns = [group, metric]
    return grouped.sort_values(metric, ascending=False)


def _label(value) -> str:
    text = str(value)
    return "نامشخص" if text in ("nan", "None", "") else text


def _pie(df: pd.DataFrame, x: str, y: str, func: str) -> dict:
    grouped = _agg(df, y, x, func)
    if grouped.empty:
        raise ChartError("داده‌ای برای این نمودار پیدا نشد.")
    if len(grouped) > MAX_PIE_SLICES:
        head = grouped.head(MAX_PIE_SLICES - 1)
        rest = float(grouped.iloc[MAX_PIE_SLICES - 1 :][y].sum())
        grouped = pd.concat([head, pd.DataFrame([{x: "سایر", y: rest}])], ignore_index=True)
    total = float(grouped[y].sum())
    if total == 0:
        raise ChartError("مجموع مقادیر صفر است و نمودار دایره‌ای معنا ندارد.")
    labels = [_label(value) for value in grouped[x].tolist()]
    values = [float(value) for value in grouped[y].tolist()]
    shares = [round(value / total * 100, 1) for value in values]
    top = max(zip(labels, shares, strict=False), key=lambda pair: pair[1])
    return {
        "type": "pie",
        "labels": labels,
        "values": values,
        "shares": shares,
        "x_label": x,
        "y_label": y,
        "title": f"سهم «{x}» از {analytics.FA_FUNC_LABEL.get(func, func)} «{y}»",
        "note": f"بیشترین سهم: «{top[0]}» با {top[1]}٪ از کل.",
        "points": [],
    }


def _bar(df: pd.DataFrame, x: str, y: str, func: str) -> dict:
    grouped = _agg(df, y, x, func)
    if grouped.empty:
        raise ChartError("داده‌ای برای این نمودار پیدا نشد.")
    labels = [_label(value) for value in grouped[x].tolist()]
    values = [float(value) for value in grouped[y].tolist()]
    return {
        "type": "bar",
        "labels": labels,
        "values": values,
        "shares": [],
        "x_label": x,
        "y_label": y,
        "title": f"{analytics.FA_FUNC_LABEL.get(func, func)} «{y}» به تفکیک «{x}»",
        "note": f"{len(labels)} دسته؛ بیشترین مقدار مربوط به «{labels[0]}».",
        "points": [],
    }


def _histogram(df: pd.DataFrame, x: str, bins: int) -> dict:
    bins = max(3, min(int(bins or DEFAULT_BINS), 50))
    series = df[x].dropna()
    if series.empty:
        raise ChartError("ستون انتخاب‌شده مقدار عددی معتبر ندارد.")
    _, edges = pd.cut(series, bins=bins, retbins=True)
    tally = pd.cut(series, bins=edges).value_counts().sort_index()
    labels = [f"{analytics._fmt(interval.left)}–{analytics._fmt(interval.right)}" for interval in tally.index]
    values = [int(value) for value in tally.tolist()]
    return {
        "type": "histogram",
        "labels": labels,
        "values": values,
        "shares": [],
        "x_label": x,
        "y_label": "تعداد",
        "title": f"توزیع «{x}» در {len(labels)} بازه",
        "note": f"{int(series.shape[0])} مقدار در {len(labels)} بازهٔ مساوی دسته‌بندی شد.",
        "points": [],
    }


def _scatter(df: pd.DataFrame, x: str, y: str) -> dict:
    frame = df[[x, y]].apply(pd.to_numeric, errors="coerce").dropna()
    if frame.empty:
        raise ChartError("جفت مقدار عددی معتبری برای این دو ستون پیدا نشد.")
    if len(frame) > MAX_SCATTER_POINTS:
        frame = frame.sample(n=MAX_SCATTER_POINTS, random_state=0)
    correlation = frame[x].corr(frame[y])
    strength = "رابطهٔ معناداری ندارد"
    if pd.notna(correlation):
        if abs(correlation) >= 0.7:
            strength = "رابطهٔ قوی "
        elif abs(correlation) >= 0.4:
            strength = "رابطهٔ متوسط "
        if abs(correlation) >= 0.4:
            strength += "مستقیم" if correlation > 0 else "معکوس"
    note = strength if pd.isna(correlation) else f"{strength} (همبستگی {correlation:.2f})."
    return {
        "type": "scatter",
        "labels": [],
        "values": [],
        "shares": [],
        "x_label": x,
        "y_label": y,
        "title": f"رابطهٔ «{x}» و «{y}»",
        "note": note,
        "points": [
            {"x": float(row[x]), "y": float(row[y])} for _, row in frame.iterrows()
        ],
    }


def build(df: pd.DataFrame, kind: str, x: str | None, y: str | None, func: str = "sum", bins: int = DEFAULT_BINS) -> dict:
    if kind not in KINDS:
        raise ChartError("نوع نمودار پشتیبانی نمی‌شود.")
    if x and x not in df.columns:
        raise ChartError("ستون انتخاب‌شده در این دیتاست وجود ندارد.")
    if y and y not in df.columns:
        raise ChartError("ستون عددی انتخاب‌شده در این دیتاست وجود ندارد.")

    numeric = analytics.numeric_columns(df)
    dates = analytics.detect_date_columns(df)
    categorical = analytics.categorical_columns(df, dates)

    if kind == "histogram":
        column = x or (numeric[0] if numeric else None)
        if column not in numeric:
            raise ChartError("هیستوگرام فقط برای ستون عددی قابل رسم است.")
        return _histogram(df, column, bins)

    if kind == "scatter":
        if len(numeric) < 2:
            raise ChartError("برای پراکندگی حداقل دو ستون عددی لازم است.")
        x_col, y_col = x or numeric[0], y or next(col for col in numeric if col != (x or numeric[0]))
        if x_col not in numeric or y_col not in numeric or x_col == y_col:
            raise ChartError("پراکندگی به دو ستون عددی متفاوت نیاز دارد.")
        return _scatter(df, x_col, y_col)

    group = x or (categorical[0] if categorical else None)
    metric = y or (numeric[0] if numeric else None)
    if group not in categorical:
        raise ChartError("نمودار دسته‌ای به یک ستون متنی نیاز دارد.")
    if metric not in numeric:
        raise ChartError("نمودار دسته‌ای به یک ستون عددی نیاز دارد.")
    return _pie(df, group, metric, func) if kind == "pie" else _bar(df, group, metric, func)


def options(df: pd.DataFrame) -> list[dict]:
    """پیشنهاد نمودارهای متناسب با نوع ستون‌ها، با تضمین تنوع انواع."""
    numeric = analytics.numeric_columns(df)
    dates = analytics.detect_date_columns(df)
    categorical = [col for col in analytics.categorical_columns(df, dates) if df[col].nunique(dropna=True) > 0]

    bars: list[dict] = []
    pies: list[dict] = []
    for group in categorical[:3]:
        cardinality = int(df[group].nunique(dropna=True))
        for metric in numeric[:2]:
            bars.append({
                "kind": "bar",
                "x": group,
                "y": metric,
                "title": f"{metric} بر اساس {group}",
                "reason": "یک ستون متنی و یک ستون عددی",
            })
            if 1 < cardinality <= MAX_PIE_SLICES:
                pies.append({
                    "kind": "pie",
                    "x": group,
                    "y": metric,
                    "title": f"سهم {group} از {metric}",
                    "reason": f"{cardinality} دستهٔ متمایز، مناسب سهم‌بندی",
                })

    histograms = [
        {
            "kind": "histogram",
            "x": metric,
            "y": None,
            "title": f"توزیع {metric}",
            "reason": "ستون عددی، مناسب بررسی پراکندگی",
        }
        for metric in numeric[:2]
    ]

    scatters = []
    if len(numeric) >= 2:
        scatters.append({
            "kind": "scatter",
            "x": numeric[0],
            "y": numeric[1],
            "title": f"رابطهٔ {numeric[0]} و {numeric[1]}",
            "reason": "دو ستون عددی، مناسب بررسی همبستگی",
        })

    # اول یک نمونه از هر نوع تا هر شکل داده نماینده داشته باشد، بعد بقیه.
    ordered: list[dict] = []
    for bucket in (bars, pies, histograms, scatters):
        if bucket:
            ordered.append(bucket[0])
    for bucket in (bars, pies, histograms, scatters):
        ordered.extend(bucket[1:])

    seen = set()
    unique = []
    for item in ordered:
        key = (item["kind"], item["x"], item["y"])
        if key in seen:
            continue
        seen.add(key)
        item["id"] = f"{item['kind']}-{item['x']}-{item['y'] or ''}"
        unique.append(item)
    return unique[:9]

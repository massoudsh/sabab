import pandas as pd
from app import analytics, jalali
from app.textnorm import normalize, tokens


def test_digits_are_normalized():
    assert normalize("۱۲۳۴۵۶۷۸۹۰") == "1234567890"
    assert normalize("١٢٣٤٥٦٧٨٩٠") == "1234567890"


def test_arabic_letters_and_zwnj():
    assert normalize("كتاب") == "کتاب"
    assert tokens("به‌تفکیک فروش") == ["به", "تفکیک", "فروش"]


def test_jalali_month_boundary_is_respected():
    jan31 = jalali.parse_jalali_series(pd.Series(["1403/01/31"]))[0]
    feb01 = jalali.parse_jalali_series(pd.Series(["1403/02/01"]))[0]
    assert jalali.to_period_label(jan31) == "1403-01"
    assert jalali.to_period_label(feb01) == "1403-02"


def test_aggregation_with_persian_digits_and_separators():
    frame = pd.DataFrame({"تاریخ": ["1403/01/05", "1403/01/06"], "فروش": [1200, "1,000"]})
    assert analytics.detect_date_columns(frame) == ["تاریخ"]
    assert jalali.is_jalali_series(frame["تاریخ"])


def test_monthly_grouping_uses_jalali_boundaries():
    frame = pd.DataFrame({
        "تاریخ": ["1403/01/31", "1403/02/01", "1403/02/15"],
        "فروش": [10, 20, 30],
    })
    result = analytics.trend_by_period(frame, "فروش", "تاریخ", "sum")
    assert result["labels"] == ["1403-01", "1403-02"]
    assert result["series"][0]["data"] == [10.0, 50.0]

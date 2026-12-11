"""لایهٔ LLM مکمل برای سؤال‌هایی که موتور قانون‌محور نمی‌فهمد.

اصل ایمنی: مدل **هرگز کد اجرا نمی‌کند**. خروجی مدل فقط یک «طرح» ساختاریافتهٔ
JSON است (سنجه، بُعد گروه‌بندی، تابع تجمیع، فیلترها) که پیش از اجرا در برابر
schema دیتاست اعتبارسنجی می‌شود و سپس با همان توابع ``analytics`` اجرا می‌شود.
اگر مدل کد یا هر چیز دیگری برگرداند، رد می‌شود.

فعال‌سازی با ``CHERA_LLM_URL`` (نشانی کامل chat completions سازگار با OpenAI).
پیش‌فرض خاموش است و مسیر قانون‌محور همیشه اول امتحان می‌شود.

حریم خصوصی: فقط نام و نوع ستون‌ها فرستاده می‌شود، نه ردیف‌های داده؛ و متن سؤال
پیش از ارسال برای PII پاک‌سازی می‌شود. برای فرستادن نمونهٔ مقادیر
``CHERA_LLM_INCLUDE_SAMPLES=1`` لازم است.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import time
import urllib.request

import pandas as pd

from . import analytics, nlu

log = logging.getLogger(__name__)

PROMPT_VERSION = "chera-nlu-2026-12-01"
ALLOWED_FUNCS = {"sum", "mean", "max", "min", "count"}
ALLOWED_INTENTS = {"aggregate", "groupby"}
MAX_QUESTION_CHARS = 600

_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")
_PHONE = re.compile(r"(?<!\d)0?9\d{9}(?!\d)")
_CARD = re.compile(r"(?<!\d)\d{16}(?!\d)")
_NATIONAL_ID = re.compile(r"(?<!\d)\d{10}(?!\d)")
_REFUSAL = re.compile(r"(شماره\s*تلفن|ایمیل)\s+(همه|تمام|کل)\s+(مشتریان|کاربران)")


def enabled() -> bool:
    return bool(os.environ.get("CHERA_LLM_URL", "").strip())


def info() -> dict:
    return {
        "enabled": enabled(),
        "model": os.environ.get("CHERA_LLM_MODEL", ""),
        "small_model": os.environ.get("CHERA_LLM_SMALL_MODEL", ""),
        "prompt_version": PROMPT_VERSION,
        "samples_sent": os.environ.get("CHERA_LLM_INCLUDE_SAMPLES", "") == "1",
    }


def redact(text: str) -> str:
    """حذف PII رایج از متن پیش از ارسال به مدل بیرونی."""
    text = _EMAIL.sub("[ایمیل]", text or "")
    text = _CARD.sub("[کارت]", text)
    text = _PHONE.sub("[تلفن]", text)
    text = _NATIONAL_ID.sub("[شناسه]", text)
    return text[:MAX_QUESTION_CHARS]


def refused(question: str) -> bool:
    return bool(_REFUSAL.search(question or ""))


def choose_model(question: str) -> str:
    """مسیریابی هزینه: سؤال کوتاه و ساده به مدل کوچک می‌رود."""
    default = os.environ.get("CHERA_LLM_MODEL", "default")
    small = os.environ.get("CHERA_LLM_SMALL_MODEL", "")
    if small and len(question or "") < 60:
        return small
    return default


def _schema(df: pd.DataFrame) -> str:
    date_cols = set(analytics.detect_date_columns(df))
    numeric = set(analytics.numeric_columns(df))
    lines = []
    for column in df.columns:
        kind = "date" if column in date_cols else ("number" if column in numeric else "text")
        line = f"- {column} ({kind})"
        if os.environ.get("CHERA_LLM_INCLUDE_SAMPLES", "") == "1":
            samples = df[column].dropna().astype(str).unique()[:3]
            if len(samples):
                line += " نمونه: " + " | ".join(str(value) for value in samples)
        lines.append(line)
    return "\n".join(lines)


def build_prompt(question: str, df: pd.DataFrame) -> list[dict]:
    system = (
        "تو فقط یک مترجم سؤال فارسی به طرح تحلیلی JSON هستی. "
        "فقط یک شیء JSON با کلیدهای intent, metric_col, group_col, func, filters برگردان. "
        "intent یکی از aggregate|groupby|unsupported باشد. func یکی از sum|mean|max|min|count. "
        "metric_col باید دقیقاً یکی از ستون‌های عددی باشد. group_col اختیاری و یکی از ستون‌های متنی. "
        "filters یک شیء از نام ستون به مقدار رشته‌ای است. هیچ توضیح یا کدی ننویس."
    )
    user = f"ستون‌های دیتاست:\n{_schema(df)}\n\nسؤال: {redact(question)}"
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def _call_model(messages: list[dict], model: str) -> str:
    url = os.environ["CHERA_LLM_URL"]
    payload = json.dumps({"model": model, "messages": messages, "temperature": 0}).encode("utf-8")
    request = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"})
    api_key = os.environ.get("CHERA_LLM_API_KEY")
    if api_key:
        request.add_header("Authorization", f"Bearer {api_key}")
    timeout = float(os.environ.get("CHERA_LLM_TIMEOUT", "15"))
    with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 - URL از پیکربندی اپراتور است
        data = json.loads(response.read().decode("utf-8"))
    return data["choices"][0]["message"]["content"]


def parse_plan(text: str) -> dict | None:
    """خروجی متنی مدل را به طرح JSON تبدیل می‌کند؛ هر چیز غیر JSON رد می‌شود."""
    cleaned = (text or "").strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.strip("`")
        cleaned = cleaned.split("\n", 1)[1] if "\n" in cleaned else cleaned
    try:
        plan = json.loads(cleaned)
    except (ValueError, TypeError):
        return None
    return plan if isinstance(plan, dict) else None


def validate_plan(plan: dict, df: pd.DataFrame) -> str | None:
    """خطای اعتبارسنجی را برمی‌گرداند یا None اگر طرح معتبر باشد."""
    intent = plan.get("intent")
    if intent not in ALLOWED_INTENTS:
        return "intent نامعتبر"
    metric = plan.get("metric_col")
    if metric not in analytics.numeric_columns(df):
        return "ستون سنجه نامعتبر"
    if plan.get("func", "sum") not in ALLOWED_FUNCS:
        return "تابع تجمیع نامعتبر"
    group = plan.get("group_col")
    if group and group not in df.columns:
        return "ستون گروه نامعتبر"
    filters = plan.get("filters") or {}
    if not isinstance(filters, dict):
        return "فیلتر نامعتبر"
    for key, value in filters.items():
        if key not in df.columns or not isinstance(value, (str, int, float)):
            return "کلید فیلتر نامعتبر"
    return None


def to_intent(plan: dict) -> nlu.ParsedIntent:
    return nlu.ParsedIntent(
        kind="groupby" if plan.get("group_col") else "aggregate",
        metric_col=plan["metric_col"],
        group_col=plan.get("group_col"),
        func=plan.get("func", "sum"),
        filters={key: str(value) for key, value in (plan.get("filters") or {}).items()},
        reason="llm",
    )


def trace(user: dict | None, model: str, ok: bool, latency_ms: int, question: str, reason: str | None = None) -> None:
    """ثبت ردیابیِ بدون دادهٔ خام (فقط هش سؤال) برای پایش و ارزیابی مدل."""
    try:
        from . import workspace

        workspace.add_record(
            "llm_traces",
            {
                "workspace_id": (user or {}).get("workspace_id"),
                "owner_id": (user or {}).get("id"),
                "model": model,
                "prompt_version": PROMPT_VERSION,
                "latency_ms": latency_ms,
                "ok": ok,
                "reason": reason,
                "question_hash": hashlib.sha256((question or "").encode("utf-8")).hexdigest()[:16],
            },
        )
    except Exception:  # noqa: BLE001 - ردیابی نباید مسیر پاسخ را بشکند
        log.exception("llm trace failed")


def plan_question(question: str, df: pd.DataFrame, user: dict | None = None) -> nlu.ParsedIntent | None:
    """برای سؤال‌های خارج از پوشش قانون‌محور یک intent از مدل می‌سازد."""
    if not enabled() or refused(question):
        return None
    model = choose_model(question)
    started = time.monotonic()
    try:
        text = _call_model(build_prompt(question, df), model)
    except Exception:  # noqa: BLE001 - خطای شبکه نباید درخواست را بشکند
        log.exception("llm call failed")
        trace(user, model, False, int((time.monotonic() - started) * 1000), question, "network")
        return None
    latency = int((time.monotonic() - started) * 1000)
    plan = parse_plan(text)
    if not plan:
        trace(user, model, False, latency, question, "unparseable")
        return None
    error = validate_plan(plan, df)
    if error:
        trace(user, model, False, latency, question, error)
        return None
    trace(user, model, True, latency, question)
    return to_intent(plan)

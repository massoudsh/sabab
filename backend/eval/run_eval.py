"""ارزیابی رگرسیونی NLU روی مجموعهٔ طلایی.

اجرا: ``PYTHONPATH=backend python -m eval.run_eval``
خروجی JSON با دقت intent و دقت پاسخ، به‌همراه فهرست خطاها.
"""
from __future__ import annotations

import json
from pathlib import Path

from app import nlu
from app.main import _answer

from .fixtures import dataframe

HERE = Path(__file__).resolve().parent


def load_cases() -> list[dict]:
    lines = (HERE / "golden_questions.jsonl").read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines if line.strip()]


def run() -> dict:
    frame = dataframe()
    cases = load_cases()
    intent_hits = 0
    answer_hits = 0
    failures = []
    for case in cases:
        intent = nlu.parse_question(case["question"], frame)
        response = _answer(frame, intent, "rules")
        intent_ok = intent.kind == case["intent"]
        answer_ok = case["answer_contains"] in response.answer
        intent_hits += intent_ok
        answer_hits += answer_ok
        if not (intent_ok and answer_ok):
            failures.append({
                "question": case["question"],
                "expected_intent": case["intent"],
                "actual_intent": intent.kind,
                "answer": response.answer,
                "expected_contains": case["answer_contains"],
            })
    total = len(cases) or 1
    return {
        "total": len(cases),
        "intent_accuracy": round(intent_hits / total, 4),
        "answer_accuracy": round(answer_hits / total, 4),
        "failures": failures,
    }


if __name__ == "__main__":
    print(json.dumps(run(), ensure_ascii=False, indent=2))

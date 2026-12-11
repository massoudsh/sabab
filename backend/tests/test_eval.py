import json

from eval.run_eval import run

BASELINE = json.loads(open("backend/eval/baseline.json", encoding="utf-8").read())


def test_nlu_meets_baseline():
    result = run()
    assert result["intent_accuracy"] >= BASELINE["intent_accuracy"], result["failures"]
    assert result["answer_accuracy"] >= BASELINE["answer_accuracy"], result["failures"]


def test_eval_covers_every_intent():
    result = run()
    assert result["total"] >= 10

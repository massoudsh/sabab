import pytest

from app import datastore, nlu

SALES_CSV = (
    "شهر,محصول,فروش,تاریخ\n"
    "تهران,الف,100,1403/01/05\n"
    "تهران,ب,50,1403/01/06\n"
    "شیراز,الف,30,1403/02/05\n"
    "شیراز,ب,20,1403/02/06\n"
).encode("utf-8")


@pytest.fixture
def sales(isolated):
    meta = isolated.post("/api/datasets/upload", files={"file": ("sales.csv", SALES_CSV)}).json()
    return isolated, meta["id"]


def test_profile_reports_types_and_nulls(sales):
    client, dataset_id = sales
    profile = client.get(f"/api/datasets/{dataset_id}/profile").json()
    by_name = {column["name"]: column for column in profile}
    assert by_name["فروش"]["type"] == "number"
    assert by_name["فروش"]["min"] == 20.0
    assert by_name["فروش"]["max"] == 100.0
    assert by_name["شهر"]["type"] == "text"
    assert set(by_name["شهر"]["sample"]) <= {"تهران", "شیراز"}
    assert by_name["تاریخ"]["type"] == "date"
    assert all(column["null_pct"] == 0.0 for column in profile)


def test_filters_detected_from_question(sales):
    client, dataset_id = sales
    df = datastore.load_dataframe(dataset_id)
    intent = nlu.parse_question("مجموع فروش تهران چقدر است؟", df)
    assert intent.filters == {"شهر": "تهران"}
    assert intent.metric_col == "فروش"


def test_filters_are_not_applied_to_group_dimension(sales):
    client, dataset_id = sales
    df = datastore.load_dataframe(dataset_id)
    intent = nlu.parse_question("فروش به تفکیک شهر چقدر است؟", df)
    assert intent.group_col == "شهر"
    assert intent.filters == {}


def test_filter_changes_the_answer(sales):
    client, dataset_id = sales
    unfiltered = client.post("/api/ask", json={"dataset_id": dataset_id, "question": "مجموع فروش چقدر است؟"}).json()
    filtered = client.post("/api/ask", json={"dataset_id": dataset_id, "question": "مجموع فروش تهران چقدر است؟"}).json()
    assert unfiltered["filters"] == {}
    assert filtered["filters"] == {"شهر": "تهران"}
    assert "150" in filtered["answer"]
    assert "200" in unfiltered["answer"]


def test_unknown_value_does_not_create_filter(sales):
    """مقداری که در داده نیست نمی‌تواند فیلتر بسازد؛ سؤال روی کل داده پاسخ می‌گیرد."""
    client, dataset_id = sales
    result = client.post("/api/ask", json={"dataset_id": dataset_id, "question": "مجموع فروش مشهد چقدر است؟"}).json()
    assert result["filters"] == {}
    assert "200" in result["answer"]


def test_explicit_filters_override_and_apply(sales):
    """فیلتر صریح (مثلاً از کلیک روی نمودار) بر متن سؤال اولویت دارد."""
    client, dataset_id = sales
    result = client.post(
        "/api/ask",
        json={"dataset_id": dataset_id, "question": "مجموع فروش چقدر است؟", "filters": {"شهر": "شیراز"}},
    ).json()
    assert result["filters"] == {"شهر": "شیراز"}
    assert "50" in result["answer"]


def test_groupby_exposes_group_col_for_drilldown(sales):
    client, dataset_id = sales
    result = client.post("/api/ask", json={"dataset_id": dataset_id, "question": "فروش به تفکیک شهر چقدر است؟"}).json()
    assert result["group_col"] == "شهر"
    assert result["chart"]["labels"]


def test_saved_question_lifecycle(sales):
    client, dataset_id = sales
    created = client.post("/api/saved-questions", json={"dataset_id": dataset_id, "question": "مجموع فروش چقدر است؟"}).json()
    assert created["question"] == "مجموع فروش چقدر است؟"
    assert len(client.get(f"/api/saved-questions?dataset_id={dataset_id}").json()) == 1
    assert client.delete(f"/api/saved-questions/{created['id']}").status_code == 200
    assert client.get(f"/api/saved-questions?dataset_id={dataset_id}").json() == []
    assert client.post("/api/saved-questions", json={"dataset_id": dataset_id, "question": "   "}).status_code == 400


def test_kpi_target_upsert_and_attainment(sales):
    client, dataset_id = sales
    first = client.post("/api/kpi-targets", json={"dataset_id": dataset_id, "metric_col": "فروش", "target": 100}).json()
    second = client.post("/api/kpi-targets", json={"dataset_id": dataset_id, "metric_col": "فروش", "target": 400}).json()
    assert first["id"] == second["id"]
    assert len(client.get(f"/api/kpi-targets?dataset_id={dataset_id}").json()) == 1
    kpi = next(card for card in client.get(f"/api/datasets/{dataset_id}/kpis").json() if card["name"] == "فروش")
    assert kpi["target"] == 400.0
    assert kpi["attainment"] == 50.0
    assert kpi["met"] is False
    assert client.post("/api/kpi-targets", json={"dataset_id": dataset_id, "metric_col": "شهر", "target": 1}).status_code == 400


def test_deleting_dataset_cascades_new_records(sales):
    client, dataset_id = sales
    client.post("/api/saved-questions", json={"dataset_id": dataset_id, "question": "چرا فروش افت کرد؟"})
    client.post("/api/kpi-targets", json={"dataset_id": dataset_id, "metric_col": "فروش", "target": 10})
    client.delete(f"/api/datasets/{dataset_id}")
    assert client.get("/api/saved-questions").json() == []
    assert client.get("/api/kpi-targets").json() == []

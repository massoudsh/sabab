import pytest

SALES_CSV = (
    "شهر,محصول,فروش,تعداد\n"
    "تهران,الف,100,5\n"
    "تهران,ب,50,3\n"
    "شیراز,الف,40,2\n"
    "شیراز,ب,20,1\n"
    "مشهد,الف,30,2\n"
).encode()


@pytest.fixture
def sales(isolated):
    meta = isolated.post("/api/datasets/upload", files={"file": ("sales.csv", SALES_CSV)}).json()
    return isolated, meta["id"]


def test_options_suggest_all_four_chart_kinds(sales):
    client, dataset_id = sales
    options = client.get(f"/api/datasets/{dataset_id}/chart-options").json()
    kinds = {option["kind"] for option in options}
    assert kinds == {"pie", "bar", "histogram", "scatter"}
    assert all(option["id"] and option["title"] for option in options)


def test_pie_returns_shares(sales):
    client, dataset_id = sales
    result = client.get(f"/api/datasets/{dataset_id}/chart?kind=pie&x=شهر&y=فروش").json()
    assert result["type"] == "pie"
    assert len(result["labels"]) == len(result["values"]) == len(result["shares"])
    assert abs(sum(result["shares"]) - 100.0) < 1.0
    assert "تهران" in result["labels"]


def test_bar_is_sorted_descending(sales):
    client, dataset_id = sales
    result = client.get(f"/api/datasets/{dataset_id}/chart?kind=bar&x=محصول&y=فروش").json()
    assert result["values"] == sorted(result["values"], reverse=True)
    assert result["labels"][0] == "الف"


def test_histogram_bins(sales):
    client, dataset_id = sales
    result = client.get(f"/api/datasets/{dataset_id}/chart?kind=histogram&x=فروش&bins=4").json()
    assert result["type"] == "histogram"
    assert len(result["labels"]) == len(result["values"])
    assert sum(result["values"]) == 5


def test_scatter_points(sales):
    client, dataset_id = sales
    result = client.get(f"/api/datasets/{dataset_id}/chart?kind=scatter&x=فروش&y=تعداد").json()
    assert result["type"] == "scatter"
    assert len(result["points"]) == 5
    assert set(result["points"][0]) == {"x", "y"}


def test_auto_picks_a_valid_chart(sales):
    client, dataset_id = sales
    result = client.get(f"/api/datasets/{dataset_id}/chart?kind=auto").json()
    assert result["type"] in {"pie", "bar", "histogram", "scatter"}


def test_invalid_requests_are_rejected(sales):
    client, dataset_id = sales
    assert client.get(f"/api/datasets/{dataset_id}/chart?kind=pie&x=ناموجود&y=فروش").status_code == 400
    # با یک محور، محور دوم از بین ستون‌های عددی دیگری انتخاب می‌شود.
    auto_axis = client.get(f"/api/datasets/{dataset_id}/chart?kind=scatter&x=فروش")
    assert auto_axis.status_code == 200
    assert client.get(f"/api/datasets/{dataset_id}/chart?kind=scatter&x=فروش&y=شهر").status_code == 400
    assert client.get(f"/api/datasets/{dataset_id}/chart?kind=histogram&x=شهر").status_code == 400
    assert client.get(f"/api/datasets/{dataset_id}/chart?kind=pie&x=شهر&y=فروش&agg=median").status_code == 400


def test_charts_require_ownership(isolated):
    meta = isolated.post("/api/datasets/upload", files={"file": ("a.csv", SALES_CSV)}).json()
    other = isolated.post("/api/auth/register", json={"email": "other2@example.com", "name": "O", "password": "secret123"}).json()["token"]
    response = isolated.get(
        f"/api/datasets/{meta['id']}/chart?kind=bar&x=شهر&y=فروش",
        headers={"Authorization": f"Bearer {other}"},
    )
    assert response.status_code == 404

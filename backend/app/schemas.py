from __future__ import annotations

from typing import Any, Optional

from pydantic import BaseModel


class DatasetMeta(BaseModel):
    id: str
    name: str
    uploaded_at: str
    rows: int
    columns: list[str]
    truncated: bool = False
    original_rows: Optional[int] = None


class DatasetDetail(DatasetMeta):
    preview: list[dict[str, Any]]
    numeric_columns: list[str]
    date_columns: list[str]


class DatasetPage(BaseModel):
    items: list[DatasetMeta]
    total: int
    limit: int
    offset: int


class RegisterRequest(BaseModel):
    email: str
    name: str
    password: str


class LoginRequest(BaseModel):
    email: str
    password: str


class UserInfo(BaseModel):
    id: str
    email: str
    name: str


class AuthResponse(BaseModel):
    user: UserInfo
    token: str


class AskRequest(BaseModel):
    dataset_id: str
    question: str
    filters: dict[str, str] = {}


class ChartSeries(BaseModel):
    name: str
    data: list[float]


class ChartData(BaseModel):
    type: str
    labels: list[str]
    series: list[ChartSeries]


class AskResponse(BaseModel):
    ok: bool
    intent: str
    answer: str
    table: Optional[list[dict[str, Any]]] = None
    chart: Optional[ChartData] = None
    filters: dict[str, str] = {}
    group_col: Optional[str] = None
    metric_col: Optional[str] = None


class ColumnProfile(BaseModel):
    name: str
    type: str
    null_pct: float
    distinct: int
    min: Optional[Any] = None
    max: Optional[Any] = None
    sample: list[str] = []


class Insight(BaseModel):
    type: str
    severity: str
    narrative: str
    metric_col: Optional[str] = None
    group_col: Optional[str] = None
    chart: Optional[ChartData] = None


class ConnectionCreate(BaseModel):
    name: str
    kind: str = "file"
    dataset_id: str


class DashboardCreate(BaseModel):
    name: str
    dataset_id: str
    widgets: list[dict[str, Any]] = []


class AlertCreate(BaseModel):
    name: str
    dataset_id: str
    metric_col: str
    threshold: float
    direction: str = "below"


class CommentCreate(BaseModel):
    dataset_id: str
    author: str
    body: str
    dashboard_id: Optional[str] = None


class SavedQuestionCreate(BaseModel):
    dataset_id: str
    question: str
    note: Optional[str] = None


class KpiTargetCreate(BaseModel):
    dataset_id: str
    metric_col: str
    target: float
    direction: str = "at_least"


class MetricCreate(BaseModel):
    name: str
    dataset_id: str
    metric_col: str
    func: str = "sum"
    group_col: Optional[str] = None
    filters: dict[str, str] = {}

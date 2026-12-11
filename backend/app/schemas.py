from __future__ import annotations

from typing import Any

from pydantic import BaseModel


class DatasetMeta(BaseModel):
    id: str
    name: str
    uploaded_at: str
    rows: int
    columns: list[str]
    truncated: bool = False
    original_rows: int | None = None
    source: str | None = None
    storage: str | None = None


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
    role: str = "member"
    workspace_id: str | None = None


class AuthResponse(BaseModel):
    user: UserInfo
    token: str


class WorkspaceInfo(BaseModel):
    id: str
    name: str
    role: str
    members: list[UserInfo] = []
    invite_code: str | None = None


class JoinWorkspaceRequest(BaseModel):
    code: str
    role: str = "member"


class RoleUpdate(BaseModel):
    role: str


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
    table: list[dict[str, Any]] | None = None
    chart: ChartData | None = None
    filters: dict[str, str] = {}
    group_col: str | None = None
    metric_col: str | None = None
    source: str | None = None


class ChatEntry(BaseModel):
    id: str
    question: str
    answer: str
    intent: str
    filters: dict[str, str] = {}
    created_at: str


class ChatHistoryPage(BaseModel):
    items: list[ChatEntry]
    total: int


class ColumnProfile(BaseModel):
    name: str
    type: str
    null_pct: float
    distinct: int
    min: Any | None = None
    max: Any | None = None
    sample: list[str] = []


class Insight(BaseModel):
    type: str
    severity: str
    narrative: str
    key: str | None = None
    suggestion: str | None = None
    feedback: bool | None = None
    metric_col: str | None = None
    group_col: str | None = None
    chart: ChartData | None = None


class InsightFeedbackCreate(BaseModel):
    dataset_id: str
    key: str
    helpful: bool


class InsightConfigUpdate(BaseModel):
    trend_pct: float | None = None
    concentration_pct: float | None = None
    null_pct: float | None = None
    outlier_z: float | None = None
    seasonality: bool | None = None


class ConnectionCreate(BaseModel):
    name: str
    kind: str = "file"
    dataset_id: str
    config: dict[str, Any] = {}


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
    dashboard_id: str | None = None


class SavedQuestionCreate(BaseModel):
    dataset_id: str
    question: str
    note: str | None = None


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
    group_col: str | None = None
    filters: dict[str, str] = {}


class VizPoint(BaseModel):
    x: float
    y: float


class VizData(BaseModel):
    type: str
    labels: list[str] = []
    values: list[float] = []
    shares: list[float] = []
    points: list[VizPoint] = []
    x_label: str | None = None
    y_label: str | None = None
    title: str = ""
    note: str | None = None


class ChartOption(BaseModel):
    id: str
    kind: str
    x: str
    y: str | None = None
    title: str
    reason: str

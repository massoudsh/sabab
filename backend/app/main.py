from __future__ import annotations

import logging
import os
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, File, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from . import (
    analytics,
    audit,
    auth,
    charts,
    connectors,
    datastore,
    demo,
    insights,
    llm,
    logging_setup,
    metrics,
    nlu,
    observability,
    scheduler,
    workspace,
)
from .schemas import (
    AlertCreate,
    AskRequest,
    AskResponse,
    AuthResponse,
    ChartOption,
    ChatHistoryPage,
    ColumnProfile,
    CommentCreate,
    ConnectionCreate,
    DashboardCreate,
    DatasetDetail,
    DatasetMeta,
    DatasetPage,
    Insight,
    InsightConfigUpdate,
    InsightFeedbackCreate,
    JoinWorkspaceRequest,
    KpiTargetCreate,
    LoginRequest,
    MetricCreate,
    RegisterRequest,
    RoleUpdate,
    SavedQuestionCreate,
    UserInfo,
    VizData,
    WorkspaceInfo,
)

FRONTEND_DIR = Path(__file__).resolve().parent.parent.parent / "frontend"
LANDING_DIR = Path(__file__).resolve().parent.parent.parent / "landing"

PUBLIC_API_PATHS = {"/api/health", "/api/auth/register", "/api/auth/login", "/api/demo"}
MAX_PAGE_SIZE = 200
LOG = logging.getLogger("chera.request")


@asynccontextmanager
async def lifespan(app: FastAPI):
    logging_setup.setup_logging()
    demo.seed()
    scheduler.start()
    yield
    scheduler.stop()


app = FastAPI(
    title="چرا (Chera) — AI Data-to-Decision Copilot",
    description="آپلود CSV/Excel، پرسش فارسی و تصمیم‌گیری از روی داده.",
    version="1.0.0",
    lifespan=lifespan,
)

observability.setup_tracing(app)

ALLOWED_ORIGINS = [o.strip() for o in os.environ.get("CHERA_ALLOWED_ORIGINS", "").split(",") if o.strip()]
if ALLOWED_ORIGINS:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=ALLOWED_ORIGINS,
        allow_methods=["GET", "POST", "PATCH", "DELETE"],
        allow_headers=["Content-Type", "Authorization"],
    )


def _bearer_token(request: Request) -> str | None:
    header = request.headers.get("Authorization", "")
    if header.lower().startswith("bearer "):
        return header[7:].strip()
    return None


@app.middleware("http")
async def require_session(request: Request, call_next):
    """احراز هویت، لاگ ساخت‌یافته و ثبت audit در یک جا."""
    request_id = logging_setup.new_request_id()
    logging_setup.request_id_var.set(request_id)
    started = time.monotonic()
    path = request.url.path

    if path.startswith("/api/") and path not in PUBLIC_API_PATHS and request.method != "OPTIONS":
        user = auth.user_for_token(_bearer_token(request))
        if not user and demo.enabled():
            user = demo.demo_user()
        if not user:
            return JSONResponse(status_code=401, content={"detail": "برای دسترسی باید وارد شوید."}, headers={"X-Request-ID": request_id})
        request.state.user = user

    response = await call_next(request)
    response.headers["X-Request-ID"] = request_id

    user = getattr(request.state, "user", None)
    if path.startswith("/api/") and request.method not in ("GET", "OPTIONS", "HEAD"):
        audit.record(user, f"{request.method} {path}", status=response.status_code)
    LOG.info(
        "request",
        extra={
            "method": request.method,
            "path": path,
            "status": response.status_code,
            "duration_ms": int((time.monotonic() - started) * 1000),
            "user_id": (user or {}).get("id"),
        },
    )
    return response


def current_user(request: Request) -> dict:
    user = getattr(request.state, "user", None)
    if not user:
        raise HTTPException(status_code=401, detail="برای دسترسی باید وارد شوید.")
    return user


def writer_user(user: dict = Depends(current_user)) -> dict:
    if user.get("role") == "viewer":
        raise HTTPException(status_code=403, detail="نقش «فقط خواندن» اجازهٔ تغییر ندارد.")
    return user


def admin_user(user: dict = Depends(current_user)) -> dict:
    if user.get("role") != "admin":
        raise HTTPException(status_code=403, detail="این عملیات فقط برای مدیر فضای کاری است.")
    return user


User = Depends(current_user)
Writer = Depends(writer_user)
Admin = Depends(admin_user)


# ------------------------------------------------------------------ tenancy


def _workspace_id(user: dict) -> str:
    return user.get("workspace_id") or user["id"]


def _visible(record: dict, user: dict) -> bool:
    if (record.get("workspace_id") or record.get("owner_id")) == _workspace_id(user):
        return True
    return record.get("owner_id") == user["id"]


def _list(kind: str, user: dict) -> list[dict]:
    return [record for record in workspace.list_records(kind) if _visible(record, user)]


def _record(kind: str, record_id: str, user: dict) -> dict:
    record = workspace.get_record(kind, record_id)
    if not record or not _visible(record, user):
        raise HTTPException(status_code=404, detail="مورد پیدا نشد.")
    return record


def _meta(dataset_id: str, user: dict) -> dict:
    meta = datastore.get_meta(dataset_id)
    if not meta:
        raise HTTPException(status_code=404, detail="دیتاست پیدا نشد.")
    if (meta.get("workspace_id") or meta.get("owner_id")) == _workspace_id(user) or meta.get("owner_id") == user["id"]:
        return meta
    raise HTTPException(status_code=404, detail="دیتاست پیدا نشد.")


def _require_dataset(dataset_id: str, user: dict) -> tuple[dict, object]:
    meta = _meta(dataset_id, user)
    try:
        return meta, datastore.load_dataframe(dataset_id)
    except datastore.DatasetError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


def _base(user: dict) -> dict:
    return {"owner_id": user["id"], "workspace_id": _workspace_id(user)}


# ------------------------------------------------------------------ system


@app.get("/api/health")
def health():
    return {"status": "ok"}


@app.get("/api/demo")
def demo_status():
    if not demo.enabled():
        return {"enabled": False}
    return {"enabled": True, "user": demo.public_demo_user(), "dataset": demo.DEMO_DATASET_NAME}


@app.post("/api/demo/reset")
def demo_reset(user: dict = Writer):
    if not demo.enabled():
        raise HTTPException(status_code=404, detail="حالت نمایشی فعال نیست.")
    demo.reset()
    return {"ok": True}


@app.get("/api/llm/info")
def llm_info(user: dict = User):
    return llm.info()


# ------------------------------------------------------------------ auth


@app.post("/api/auth/register", response_model=AuthResponse)
def register(payload: RegisterRequest):
    try:
        user, token = auth.register(payload.email, payload.name, payload.password)
    except auth.AuthError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"user": auth.public_user(user), "token": token}


@app.post("/api/auth/login", response_model=AuthResponse)
def login(payload: LoginRequest):
    try:
        user, token = auth.authenticate(payload.email, payload.password)
    except auth.AuthError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    return {"user": auth.public_user(user), "token": token}


@app.post("/api/auth/logout")
def logout(request: Request):
    auth.logout(_bearer_token(request))
    return {"ok": True}


@app.get("/api/auth/me", response_model=UserInfo)
def me(user: dict = User):
    return auth.public_user(user)


# ------------------------------------------------------------------ workspace


@app.get("/api/workspace", response_model=WorkspaceInfo)
def get_workspace(user: dict = User):
    workspace_id = _workspace_id(user)
    record = workspace.get_record("workspaces", workspace_id) or {}
    is_admin = user.get("role") == "admin"
    return {
        "id": workspace_id,
        "name": record.get("name", "فضای کاری"),
        "role": user.get("role", "member"),
        "members": auth.list_members(workspace_id),
        "invite_code": record.get("invite_code") if is_admin else None,
    }


@app.post("/api/workspace/invite/rotate")
def rotate_invite(user: dict = Admin):
    return {"invite_code": auth.rotate_invite(_workspace_id(user))}


@app.post("/api/workspace/join", response_model=UserInfo)
def join_workspace(payload: JoinWorkspaceRequest, user: dict = Writer):
    try:
        updated = auth.join_workspace(user, payload.code, payload.role)
    except auth.AuthError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return auth.public_user(updated)


@app.patch("/api/workspace/members/{user_id}", response_model=UserInfo)
def update_member(user_id: str, payload: RoleUpdate, user: dict = Admin):
    try:
        updated = auth.set_role(_workspace_id(user), user_id, payload.role)
    except auth.AuthError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return auth.public_user(updated)


@app.delete("/api/workspace/members/{user_id}")
def remove_member(user_id: str, user: dict = Admin):
    try:
        auth.remove_member(_workspace_id(user), user_id)
    except auth.AuthError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True}


@app.get("/api/audit")
def list_audit(limit: int = 200, user: dict = Admin):
    return audit.list_events(_workspace_id(user), limit)


# ------------------------------------------------------------------ chat history


def _save_chat(user: dict, dataset_id: str, question: str, response: AskResponse) -> None:
    workspace.add_record(
        "chat_history",
        {
            **_base(user),
            "dataset_id": dataset_id,
            "question": question[:500],
            "answer": response.answer[:2000],
            "intent": response.intent,
            "filters": response.filters,
        },
    )


@app.get("/api/chat-history", response_model=ChatHistoryPage)
def list_chat_history(dataset_id: str | None = None, limit: int = 50, offset: int = 0, user: dict = User):
    limit = max(1, min(limit, MAX_PAGE_SIZE))
    offset = max(0, offset)
    items = [entry for entry in _list("chat_history", user) if not dataset_id or entry["dataset_id"] == dataset_id]
    items.sort(key=lambda entry: entry["created_at"], reverse=True)
    return {"items": items[offset : offset + limit], "total": len(items)}


@app.delete("/api/chat-history")
def clear_chat_history(dataset_id: str | None = None, user: dict = Writer):
    removed = 0
    for entry in _list("chat_history", user):
        if dataset_id and entry["dataset_id"] != dataset_id:
            continue
        workspace.delete_record("chat_history", entry["id"])
        removed += 1
    return {"ok": True, "removed": removed}


# ------------------------------------------------------------------ insights


def _insight_config(user: dict) -> dict:
    record = next((item for item in workspace.list_records("insight_configs") if item.get("workspace_id") == _workspace_id(user)), None)
    return (record or {}).get("config") or {}


def _feedback_map(user: dict, dataset_id: str) -> dict:
    return {
        item["key"]: item["helpful"]
        for item in workspace.list_records("insight_feedback")
        if item.get("workspace_id") == _workspace_id(user) and item.get("dataset_id") == dataset_id
    }


@app.get("/api/datasets/{dataset_id}/insights", response_model=list[Insight])
def get_insights(dataset_id: str, user: dict = User):
    _, df = _require_dataset(dataset_id, user)
    return insights.generate_insights(df, _insight_config(user), _feedback_map(user, dataset_id))


@app.post("/api/insights/feedback")
def insight_feedback(payload: InsightFeedbackCreate, user: dict = Writer):
    _meta(payload.dataset_id, user)
    existing = next(
        (
            item
            for item in workspace.list_records("insight_feedback")
            if item.get("workspace_id") == _workspace_id(user)
            and item.get("dataset_id") == payload.dataset_id
            and item.get("key") == payload.key
        ),
        None,
    )
    if existing:
        workspace.update_record("insight_feedback", existing["id"], {"helpful": payload.helpful})
    else:
        workspace.add_record(
            "insight_feedback",
            {"dataset_id": payload.dataset_id, "key": payload.key, "helpful": payload.helpful, **_base(user)},
        )
    return {"ok": True}


@app.get("/api/insight-config")
def get_insight_config(user: dict = User):
    return {**insights.DEFAULT_CONFIG, **_insight_config(user)}


@app.post("/api/insight-config")
def update_insight_config(payload: InsightConfigUpdate, user: dict = Admin):
    merged = {**insights.DEFAULT_CONFIG, **_insight_config(user)}
    merged.update({key: value for key, value in payload.model_dump().items() if value is not None})
    record = next((item for item in workspace.list_records("insight_configs") if item.get("workspace_id") == _workspace_id(user)), None)
    if record:
        workspace.update_record("insight_configs", record["id"], {"config": merged})
    else:
        workspace.add_record("insight_configs", {"workspace_id": _workspace_id(user), "config": merged, **_base(user)})
    return merged


# ------------------------------------------------------------------ connections


@app.get("/api/connections")
def list_connections(user: dict = User):
    return _list("connections", user)


@app.post("/api/connections")
def create_connection(payload: ConnectionCreate, user: dict = Writer):
    _meta(payload.dataset_id, user)
    try:
        connectors.validate_config(payload.kind, payload.config)
    except connectors.ConnectorError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return workspace.add_record("connections", {**payload.model_dump(), **_base(user)})


@app.post("/api/connections/{connection_id}/sync")
def sync_connection(connection_id: str, user: dict = Writer):
    connection = _record("connections", connection_id, user)
    kind = connection.get("kind")
    if kind in (None, "file"):
        raise HTTPException(status_code=400, detail="منبع فایل با آپلود مجدد همگام می‌شود.")
    try:
        frame = connectors.fetch(kind, connection.get("config") or {})
        meta = datastore.replace_data(connection["dataset_id"], frame, source=kind)
    except (connectors.ConnectorError, datastore.DatasetError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    workspace.update_record("connections", connection_id, {"last_synced_at": meta["uploaded_at"]})
    return {"ok": True, "dataset": meta}


@app.get("/api/connections/{connection_id}/source")
def get_connection_source(connection_id: str, user: dict = User):
    connection = _record("connections", connection_id, user)
    meta = _meta(connection["dataset_id"], user)
    return {"connection": connection, "uploaded_at": meta["uploaded_at"], "rows": meta["rows"], "live_sync": connection.get("kind") not in (None, "file")}


# ------------------------------------------------------------------ dashboards / alerts / notifications


@app.get("/api/dashboards")
def list_dashboards(user: dict = User):
    return _list("dashboards", user)


@app.post("/api/dashboards")
def create_dashboard(payload: DashboardCreate, user: dict = Writer):
    _meta(payload.dataset_id, user)
    return workspace.add_record("dashboards", {**payload.model_dump(), **_base(user)})


@app.delete("/api/dashboards/{dashboard_id}")
def delete_dashboard(dashboard_id: str, user: dict = Writer):
    _record("dashboards", dashboard_id, user)
    workspace.delete_record("dashboards", dashboard_id)
    return {"ok": True}


def _alert_view(alert: dict, user: dict) -> dict:
    try:
        _, df = _require_dataset(alert["dataset_id"], user)
        value = analytics.aggregate_column(df, alert["metric_col"], "mean")
        triggered = value is not None and (
            (alert["direction"] == "below" and value < alert["threshold"])
            or (alert["direction"] == "above" and value > alert["threshold"])
        )
        return {**alert, "current_value": value, "triggered": triggered}
    except (KeyError, datastore.DatasetError, HTTPException):
        return {**alert, "current_value": None, "triggered": False}


@app.get("/api/alerts")
def list_alerts(user: dict = User):
    return [_alert_view(alert, user) for alert in _list("alerts", user)]


@app.post("/api/alerts")
def create_alert(payload: AlertCreate, user: dict = Writer):
    _, df = _require_dataset(payload.dataset_id, user)
    if payload.metric_col not in analytics.numeric_columns(df):
        raise HTTPException(status_code=400, detail="ستون هشدار باید عددی باشد.")
    if payload.direction not in ("below", "above"):
        raise HTTPException(status_code=400, detail="جهت هشدار باید above یا below باشد.")
    return workspace.add_record("alerts", {**payload.model_dump(), **_base(user), "notified": False})


@app.delete("/api/alerts/{alert_id}")
def delete_alert(alert_id: str, user: dict = Writer):
    _record("alerts", alert_id, user)
    workspace.delete_record("alerts", alert_id)
    return {"ok": True}


@app.get("/api/notifications")
def list_notifications(user: dict = User):
    return _list("notifications", user)


@app.post("/api/notifications/{notification_id}/read")
def mark_notification_read(notification_id: str, user: dict = User):
    _record("notifications", notification_id, user)
    workspace.update_record("notifications", notification_id, {"read": True})
    return {"ok": True}


@app.post("/api/notifications/read-all")
def mark_all_notifications_read(user: dict = User):
    for notification in _list("notifications", user):
        if not notification.get("read"):
            workspace.update_record("notifications", notification["id"], {"read": True})
    return {"ok": True}


# ------------------------------------------------------------------ metrics / KPI / profile / forecast


@app.get("/api/metrics")
def list_metrics(dataset_id: str | None = None, user: dict = User):
    records = _list("metrics", user)
    if dataset_id:
        records = [record for record in records if record["dataset_id"] == dataset_id]
    return [{**record, "description": metrics.describe(record)} for record in records]


@app.post("/api/metrics")
def create_metric(payload: MetricCreate, user: dict = Writer):
    _, df = _require_dataset(payload.dataset_id, user)
    if not payload.name.strip():
        raise HTTPException(status_code=400, detail="نام سنجه الزامی است.")
    definition = payload.model_dump()
    try:
        metrics.validate(df, definition)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    record = workspace.add_record("metrics", {**definition, "name": payload.name.strip(), **_base(user)})
    return {**record, "description": metrics.describe(record)}


@app.delete("/api/metrics/{metric_id}")
def delete_metric(metric_id: str, user: dict = Writer):
    _record("metrics", metric_id, user)
    workspace.delete_record("metrics", metric_id)
    return {"ok": True}


@app.get("/api/metrics/{metric_id}/evaluate")
def evaluate_metric(metric_id: str, user: dict = User):
    record = _record("metrics", metric_id, user)
    _, df = _require_dataset(record["dataset_id"], user)
    result = metrics.evaluate(df, record)
    if not result["ok"]:
        raise HTTPException(status_code=400, detail=result["reason"])
    return {**result, "definition": {**record, "description": metrics.describe(record)}}


@app.get("/api/datasets/{dataset_id}/kpis")
def get_kpis(dataset_id: str, user: dict = User):
    _, df = _require_dataset(dataset_id, user)
    targets = {record["metric_col"]: record for record in _list("kpi_targets", user) if record["dataset_id"] == dataset_id}
    cards = []
    for column in analytics.numeric_columns(df)[:8]:
        value = analytics.aggregate_column(df, column, "sum")
        average = analytics.aggregate_column(df, column, "mean")
        target_record = targets.get(column)
        card = {"name": column, "sum": value, "average": average, "unit": "مقدار", "target": None, "direction": None, "attainment": None, "met": None}
        if target_record and value is not None and value != 0:
            target = float(target_record["target"])
            direction = target_record.get("direction", "at_least")
            met = value >= target if direction == "at_least" else value <= target
            attainment = (value / target * 100) if target else None
            card.update({"target": target, "direction": direction, "attainment": round(attainment, 1) if attainment is not None else None, "met": met})
        cards.append(card)
    return cards


@app.get("/api/datasets/{dataset_id}/profile", response_model=list[ColumnProfile])
def get_profile(dataset_id: str, user: dict = User):
    _, df = _require_dataset(dataset_id, user)
    return analytics.profile_columns(df)


@app.get("/api/datasets/{dataset_id}/chart-options", response_model=list[ChartOption])
def chart_options(dataset_id: str, user: dict = User):
    """نمودارهای پیشنهادی بر اساس نوع ستون‌های همین دیتاست."""
    _, df = _require_dataset(dataset_id, user)
    return charts.options(df)


@app.get("/api/datasets/{dataset_id}/chart", response_model=VizData)
def build_chart(
    dataset_id: str,
    kind: str = "auto",
    x: str | None = None,
    y: str | None = None,
    agg: str = "sum",
    bins: int = charts.DEFAULT_BINS,
    user: dict = User,
):
    _, df = _require_dataset(dataset_id, user)
    try:
        if kind == "auto":
            options = charts.options(df)
            if not options:
                raise charts.ChartError("برای این دیتاست نمودار مناسبی پیدا نشد.")
            choice = options[0]
            return charts.build(df, choice["kind"], choice["x"], choice["y"], agg, bins)
        return charts.build(df, kind, x, y, agg, bins)
    except charts.ChartError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/datasets/{dataset_id}/forecast")
def forecast(dataset_id: str, metric_col: str, date_col: str, periods: int = 3, user: dict = User):
    _, df = _require_dataset(dataset_id, user)
    if periods < 1 or periods > 12:
        raise HTTPException(status_code=400, detail="تعداد دوره‌های پیش‌بینی باید بین ۱ تا ۱۲ باشد.")
    result = analytics.forecast_by_period(df, metric_col, date_col, periods)
    if not result["ok"]:
        raise HTTPException(status_code=400, detail=result["reason"])
    return result


@app.get("/api/kpi-targets")
def list_kpi_targets(dataset_id: str | None = None, user: dict = User):
    records = _list("kpi_targets", user)
    return [record for record in records if not dataset_id or record["dataset_id"] == dataset_id]


@app.post("/api/kpi-targets")
def create_kpi_target(payload: KpiTargetCreate, user: dict = Writer):
    _, df = _require_dataset(payload.dataset_id, user)
    if payload.metric_col not in analytics.numeric_columns(df):
        raise HTTPException(status_code=400, detail="ستون هدف باید عددی باشد.")
    if payload.direction not in ("at_least", "at_most"):
        raise HTTPException(status_code=400, detail="جهت هدف باید at_least یا at_most باشد.")
    existing = next(
        (record for record in _list("kpi_targets", user)
         if record["dataset_id"] == payload.dataset_id and record["metric_col"] == payload.metric_col),
        None,
    )
    if existing:
        return workspace.update_record("kpi_targets", existing["id"], payload.model_dump()) or existing
    return workspace.add_record("kpi_targets", {**payload.model_dump(), **_base(user)})


@app.delete("/api/kpi-targets/{target_id}")
def delete_kpi_target(target_id: str, user: dict = Writer):
    _record("kpi_targets", target_id, user)
    workspace.delete_record("kpi_targets", target_id)
    return {"ok": True}


# ------------------------------------------------------------------ saved questions / comments


@app.get("/api/saved-questions")
def list_saved_questions(dataset_id: str | None = None, user: dict = User):
    records = _list("saved_questions", user)
    return [record for record in records if not dataset_id or record["dataset_id"] == dataset_id]


@app.post("/api/saved-questions")
def create_saved_question(payload: SavedQuestionCreate, user: dict = Writer):
    _meta(payload.dataset_id, user)
    if not payload.question.strip():
        raise HTTPException(status_code=400, detail="متن پرسش نمی‌تواند خالی باشد.")
    return workspace.add_record("saved_questions", {**payload.model_dump(), "question": payload.question.strip(), **_base(user)})


@app.delete("/api/saved-questions/{question_id}")
def delete_saved_question(question_id: str, user: dict = Writer):
    _record("saved_questions", question_id, user)
    workspace.delete_record("saved_questions", question_id)
    return {"ok": True}


@app.get("/api/comments")
def list_comments(dataset_id: str | None = None, user: dict = User):
    comments = _list("comments", user)
    return [comment for comment in comments if not dataset_id or comment["dataset_id"] == dataset_id]


@app.post("/api/comments")
def create_comment(payload: CommentCreate, user: dict = Writer):
    _meta(payload.dataset_id, user)
    if not payload.body.strip() or not payload.author.strip():
        raise HTTPException(status_code=400, detail="نام و متن کامنت الزامی است.")
    return workspace.add_record("comments", {**payload.model_dump(), "body": payload.body.strip(), "author": payload.author.strip(), **_base(user)})


# ------------------------------------------------------------------ datasets


@app.post("/api/datasets/upload", response_model=DatasetMeta)
async def upload_dataset(file: UploadFile = File(...), user: dict = Writer):
    content = bytearray()
    try:
        while chunk := await file.read(1024 * 1024):
            if len(content) + len(chunk) > datastore.MAX_FILE_SIZE:
                raise HTTPException(status_code=413, detail="حجم فایل بیش از سقف مجاز است.")
            content.extend(chunk)
    finally:
        await file.close()
    try:
        meta = datastore.save_upload(file.filename or "upload", content, owner_id=user["id"], workspace_id=_workspace_id(user))
    except datastore.DatasetError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return meta


@app.get("/api/datasets", response_model=DatasetPage)
def list_datasets(limit: int = 50, offset: int = 0, user: dict = User):
    limit = max(1, min(limit, MAX_PAGE_SIZE))
    offset = max(0, offset)
    datasets = datastore.list_datasets(_workspace_id(user), user["id"])
    return {"items": datasets[offset : offset + limit], "total": len(datasets), "limit": limit, "offset": offset}


@app.get("/api/datasets/{dataset_id}", response_model=DatasetDetail)
def get_dataset(dataset_id: str, user: dict = User):
    meta, df = _require_dataset(dataset_id, user)
    desc = analytics.describe(df)
    return {**meta, "preview": desc["preview"], "numeric_columns": desc["numeric_columns"], "date_columns": desc["date_columns"]}


@app.delete("/api/datasets/{dataset_id}")
def delete_dataset(dataset_id: str, user: dict = Writer):
    _meta(dataset_id, user)
    try:
        datastore.delete_dataset(dataset_id)
    except datastore.DatasetError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"ok": True, "removed": workspace.delete_dataset_records(dataset_id)}


# ------------------------------------------------------------------ ask


def _ask_response(parsed, **payload) -> AskResponse:
    return AskResponse(
        filters=getattr(parsed, "filters", None) or {},
        group_col=getattr(parsed, "group_col", None),
        metric_col=getattr(parsed, "metric_col", None),
        **payload,
    )


def _answer(df, intent, source: str) -> AskResponse:
    if intent.filters:
        scoped = analytics.apply_filters(df, intent.filters)
        if scoped.empty:
            details = "، ".join(f"{col} = {value}" for col, value in intent.filters.items())
            return _ask_response(intent, ok=False, intent=intent.kind, source=source,
                                 answer=f"هیچ ردیفی با این فیلتر پیدا نشد ({details}). فیلتر را تغییر دهید.")
        df = scoped

    if intent.kind == "aggregate":
        value = analytics.aggregate_column(df, intent.metric_col, intent.func)
        label = analytics.FA_FUNC_LABEL.get(intent.func, intent.func)
        return _ask_response(intent, ok=True, intent=intent.kind, source=source,
                             answer=f"{label} «{intent.metric_col}» برابر است با {analytics._fmt(value)}.")

    if intent.kind == "groupby":
        result = analytics.groupby_aggregate(df, intent.metric_col, intent.group_col, intent.func,
                                             top_n=intent.top_n, ascending=intent.ascending)
        label = analytics.FA_FUNC_LABEL.get(intent.func, intent.func)
        top_row = result.iloc[0] if not result.empty else None
        if top_row is not None:
            rank_word = "کمترین" if intent.ascending else "بیشترین"
            answer = (
                f"{label} «{intent.metric_col}» به تفکیک «{intent.group_col}»: "
                f"{rank_word} مقدار مربوط به «{top_row[intent.group_col]}» با "
                f"{analytics._fmt(top_row[intent.metric_col])} است."
            )
        else:
            answer = "داده‌ای برای این گروه‌بندی پیدا نشد."
        return _ask_response(intent, ok=True, intent=intent.kind, source=source, answer=answer,
                             table=result.to_dict(orient="records"),
                             chart={"type": "bar",
                                    "labels": [str(x) for x in result[intent.group_col].tolist()],
                                    "series": [{"name": label, "data": [float(x) for x in result[intent.metric_col].tolist()]}]})

    if intent.kind == "explain_change":
        result = analytics.explain_change(df, intent.metric_col, intent.group_col, intent.date_col)
        if not result["ok"]:
            return _ask_response(intent, ok=False, intent=intent.kind, source=source, answer=result["reason"])
        return _ask_response(intent, ok=True, intent=intent.kind, source=source, answer=result["narrative"],
                             table=result["breakdown"], chart=result["chart"])

    if intent.kind == "trend":
        result = analytics.trend_by_period(df, intent.metric_col, intent.date_col, intent.func)
        label = analytics.FA_FUNC_LABEL.get(intent.func, intent.func)
        data = result["series"][0]["data"]
        if len(data) >= 2:
            change = data[-1] - data[0]
            direction = "رشد" if change > 0 else ("افت" if change < 0 else "ثبات")
            answer = (f"روند {label} «{intent.metric_col}» از {result['labels'][0]} تا {result['labels'][-1]}: "
                      f"{direction} به میزان {analytics._fmt(abs(change))}.")
        else:
            answer = f"روند {label} «{intent.metric_col}» محاسبه شد."
        return _ask_response(intent, ok=True, intent=intent.kind, source=source, answer=answer, chart=result)

    cols = "، ".join(df.columns)
    return _ask_response(intent, ok=False, intent="fallback", source=source,
                         answer=("متوجه نشدم دقیقاً کدام ستون یا سنجه مدنظرتان است. "
                                 f"ستون‌های موجود در این دیتاست: {cols}. "
                                 "می‌توانید مثلاً بپرسید «مجموع فروش به تفکیک محصول چقدر است؟»."))


@app.post("/api/ask", response_model=AskResponse)
def ask(payload: AskRequest, user: dict = User):
    if not payload.question or not payload.question.strip():
        raise HTTPException(status_code=400, detail="سؤال نمی‌تواند خالی باشد.")
    _, df = _require_dataset(payload.dataset_id, user)

    question = payload.question.strip()
    intent = nlu.parse_question(question, df)
    source = "rules"
    if intent.kind == "fallback":
        llm_intent = llm.plan_question(question, df, user)
        if llm_intent is not None:
            intent, source = llm_intent, "llm"
    if payload.filters:
        intent.filters = {**intent.filters, **payload.filters}

    response = _answer(df, intent, source)
    _save_chat(user, payload.dataset_id, question, response)
    return response


# لندینگ‌پیج استاتیک (اختیاری) در /landing سرو می‌شود؛ باید پیش از mount ریشه ثبت شود.
if LANDING_DIR.exists():
    app.mount("/landing", StaticFiles(directory=str(LANDING_DIR), html=True), name="landing")

# فرانت‌اند استاتیک (بدون build) را از همین بک‌اند سرو می‌کند.
if FRONTEND_DIR.exists():
    app.mount("/", StaticFiles(directory=str(FRONTEND_DIR), html=True), name="frontend")

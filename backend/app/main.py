from __future__ import annotations

import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, File, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from . import analytics, auth, datastore, demo, insights, metrics, nlu, scheduler, workspace
from .schemas import (
    AlertCreate,
    AskRequest,
    AskResponse,
    AuthResponse,
    ColumnProfile,
    CommentCreate,
    ConnectionCreate,
    DashboardCreate,
    DatasetDetail,
    DatasetMeta,
    DatasetPage,
    Insight,
    KpiTargetCreate,
    LoginRequest,
    MetricCreate,
    RegisterRequest,
    SavedQuestionCreate,
    UserInfo,
)

FRONTEND_DIR = Path(__file__).resolve().parent.parent.parent / "frontend"
LANDING_DIR = Path(__file__).resolve().parent.parent.parent / "landing"

PUBLIC_API_PATHS = {"/api/health", "/api/auth/register", "/api/auth/login", "/api/demo"}
MAX_PAGE_SIZE = 200


@asynccontextmanager
async def lifespan(app: FastAPI):
    demo.seed()
    scheduler.start()
    yield
    scheduler.stop()


app = FastAPI(
    title="چرا (Chera) — AI Data-to-Decision Copilot",
    description="MVP بک‌اند: آپلود CSV/Excel و پاسخ به سؤال فارسی درباره‌ی داده.",
    version="0.1.0",
    lifespan=lifespan,
)

# فرانت‌اند از همین اپ سرو می‌شود؛ پس به CORS نیاز ندارد. فقط اگر می‌خواهید
# دامنه‌ی جداگانه‌ای به API دسترسی داشته باشد، آن را در CHERA_ALLOWED_ORIGINS
# (با کاما جدا شده) تعریف کنید. پیش‌فرض امن: هیچ origin خارجی مجاز نیست.
ALLOWED_ORIGINS = [origin.strip() for origin in os.environ.get("CHERA_ALLOWED_ORIGINS", "").split(",") if origin.strip()]
if ALLOWED_ORIGINS:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=ALLOWED_ORIGINS,
        allow_methods=["GET", "POST", "DELETE"],
        allow_headers=["Content-Type", "Authorization"],
    )


def _bearer_token(request: Request) -> str | None:
    header = request.headers.get("Authorization", "")
    if header.lower().startswith("bearer "):
        return header[7:].strip()
    return None


@app.middleware("http")
async def require_session(request: Request, call_next):
    """همهٔ مسیرهای API به‌جز مسیرهای عمومی نیازمند نشست معتبر هستند."""
    path = request.url.path
    if path.startswith("/api/") and path not in PUBLIC_API_PATHS and request.method != "OPTIONS":
        user = auth.user_for_token(_bearer_token(request))
        # حالت نمایشی: بدون توکن هم همه به حساب نمایشی دسترسی دارند.
        if not user and demo.enabled():
            user = demo.demo_user()
        if not user:
            return JSONResponse(status_code=401, content={"detail": "برای دسترسی باید وارد شوید."})
        request.state.user = user
    return await call_next(request)


def current_user(request: Request) -> dict:
    user = getattr(request.state, "user", None)
    if not user:
        raise HTTPException(status_code=401, detail="برای دسترسی باید وارد شوید.")
    return user


User = Depends(current_user)


@app.get("/api/health")
def health():
    return {"status": "ok"}


@app.get("/api/demo")
def demo_status():
    """وضعیت حالت نمایشی؛ فرانت‌اند از این مسیر برای رد کردن صفحهٔ ورود استفاده می‌کند."""
    if not demo.enabled():
        return {"enabled": False}
    return {"enabled": True, "user": demo.public_demo_user(), "dataset": demo.DEMO_DATASET_NAME}


@app.post("/api/demo/reset")
def demo_reset():
    if not demo.enabled():
        raise HTTPException(status_code=404, detail="حالت نمایشی فعال نیست.")
    demo.reset()
    return {"ok": True}


# ---------------------------------------------------------------- auth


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


# ---------------------------------------------------------------- ownership helpers


def _require_dataset(dataset_id: str, user: dict) -> tuple[dict, object]:
    meta = datastore.get_meta(dataset_id)
    if not meta or meta.get("owner_id") != user["id"]:
        raise HTTPException(status_code=404, detail="دیتاست پیدا نشد.")
    return meta, datastore.load_dataframe(dataset_id)


def _require_record(kind: str, record_id: str, user: dict) -> dict:
    record = workspace.get_record(kind, record_id)
    if not record or record.get("owner_id") != user["id"]:
        raise HTTPException(status_code=404, detail="مورد پیدا نشد.")
    return record


# ---------------------------------------------------------------- connections


@app.get("/api/connections")
def list_connections(user: dict = User):
    return workspace.list_records("connections", user["id"])


@app.post("/api/connections")
def create_connection(payload: ConnectionCreate, user: dict = User):
    _require_dataset(payload.dataset_id, user)
    return workspace.add_record("connections", {**payload.model_dump(), "owner_id": user["id"]})


@app.get("/api/connections/{connection_id}/source")
def get_connection_source(connection_id: str, user: dict = User):
    connection = _require_record("connections", connection_id, user)
    meta = datastore.get_meta(connection["dataset_id"])
    if not meta or meta.get("owner_id") != user["id"]:
        raise HTTPException(status_code=404, detail="دیتاست منبع پیدا نشد.")
    return {"connection": connection, "uploaded_at": meta["uploaded_at"], "rows": meta["rows"], "live_sync": False}


# ---------------------------------------------------------------- dashboards


@app.get("/api/dashboards")
def list_dashboards(user: dict = User):
    return workspace.list_records("dashboards", user["id"])


@app.post("/api/dashboards")
def create_dashboard(payload: DashboardCreate, user: dict = User):
    _require_dataset(payload.dataset_id, user)
    return workspace.add_record("dashboards", {**payload.model_dump(), "owner_id": user["id"]})


@app.delete("/api/dashboards/{dashboard_id}")
def delete_dashboard(dashboard_id: str, user: dict = User):
    _require_record("dashboards", dashboard_id, user)
    workspace.delete_record("dashboards", dashboard_id)
    return {"ok": True}


# ---------------------------------------------------------------- alerts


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
    return [_alert_view(alert, user) for alert in workspace.list_records("alerts", user["id"])]


@app.post("/api/alerts")
def create_alert(payload: AlertCreate, user: dict = User):
    _, df = _require_dataset(payload.dataset_id, user)
    if payload.metric_col not in analytics.numeric_columns(df):
        raise HTTPException(status_code=400, detail="ستون هشدار باید عددی باشد.")
    if payload.direction not in ("below", "above"):
        raise HTTPException(status_code=400, detail="جهت هشدار باید above یا below باشد.")
    return workspace.add_record("alerts", {**payload.model_dump(), "owner_id": user["id"], "notified": False})


@app.delete("/api/alerts/{alert_id}")
def delete_alert(alert_id: str, user: dict = User):
    _require_record("alerts", alert_id, user)
    workspace.delete_record("alerts", alert_id)
    return {"ok": True}


# ---------------------------------------------------------------- notifications


@app.get("/api/notifications")
def list_notifications(user: dict = User):
    return workspace.list_records("notifications", user["id"])


@app.post("/api/notifications/{notification_id}/read")
def mark_notification_read(notification_id: str, user: dict = User):
    _require_record("notifications", notification_id, user)
    workspace.update_record("notifications", notification_id, {"read": True})
    return {"ok": True}


@app.post("/api/notifications/read-all")
def mark_all_notifications_read(user: dict = User):
    for notification in workspace.list_records("notifications", user["id"]):
        if not notification.get("read"):
            workspace.update_record("notifications", notification["id"], {"read": True})
    return {"ok": True}


# ---------------------------------------------------------------- metrics (semantic layer)


def _metric_view(record: dict) -> dict:
    return {**record, "description": metrics.describe(record)}


@app.get("/api/metrics")
def list_metrics(dataset_id: str | None = None, user: dict = User):
    records = workspace.list_records("metrics", user["id"])
    if dataset_id:
        records = [record for record in records if record["dataset_id"] == dataset_id]
    return [_metric_view(record) for record in records]


@app.post("/api/metrics")
def create_metric(payload: MetricCreate, user: dict = User):
    _, df = _require_dataset(payload.dataset_id, user)
    definition = payload.model_dump()
    if not payload.name.strip():
        raise HTTPException(status_code=400, detail="نام سنجه الزامی است.")
    try:
        metrics.validate(df, definition)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _metric_view(workspace.add_record("metrics", {**definition, "name": payload.name.strip(), "owner_id": user["id"]}))


@app.delete("/api/metrics/{metric_id}")
def delete_metric(metric_id: str, user: dict = User):
    _require_record("metrics", metric_id, user)
    workspace.delete_record("metrics", metric_id)
    return {"ok": True}


@app.get("/api/metrics/{metric_id}/evaluate")
def evaluate_metric(metric_id: str, user: dict = User):
    record = _require_record("metrics", metric_id, user)
    _, df = _require_dataset(record["dataset_id"], user)
    result = metrics.evaluate(df, record)
    if not result["ok"]:
        raise HTTPException(status_code=400, detail=result["reason"])
    return {**result, "definition": _metric_view(record)}


# ---------------------------------------------------------------- KPIs and profile


@app.get("/api/datasets/{dataset_id}/kpis")
def get_kpis(dataset_id: str, user: dict = User):
    _, df = _require_dataset(dataset_id, user)
    targets = {record["metric_col"]: record for record in workspace.list_records("kpi_targets", user["id"]) if record["dataset_id"] == dataset_id}
    cards = []
    for column in analytics.numeric_columns(df)[:8]:
        value = analytics.aggregate_column(df, column, "sum")
        average = analytics.aggregate_column(df, column, "mean")
        target_record = targets.get(column)
        card = {"name": column, "sum": value, "average": average, "unit": "مقدار", "target": None, "direction": None, "attainment": None, "met": None}
        if target_record and value is not None and value != 0:
            target = float(target_record["target"])
            direction = target_record.get("direction", "at_least")
            is_top = value >= target if direction == "at_least" else value <= target
            attainment = (value / target * 100) if target else None
            card.update({"target": target, "direction": direction, "attainment": round(attainment, 1) if attainment is not None else None, "met": is_top})
        cards.append(card)
    return cards


@app.get("/api/datasets/{dataset_id}/profile", response_model=list[ColumnProfile])
def get_profile(dataset_id: str, user: dict = User):
    _, df = _require_dataset(dataset_id, user)
    return analytics.profile_columns(df)


@app.get("/api/kpi-targets")
def list_kpi_targets(dataset_id: str | None = None, user: dict = User):
    records = workspace.list_records("kpi_targets", user["id"])
    return [record for record in records if not dataset_id or record["dataset_id"] == dataset_id]


@app.post("/api/kpi-targets")
def create_kpi_target(payload: KpiTargetCreate, user: dict = User):
    _, df = _require_dataset(payload.dataset_id, user)
    if payload.metric_col not in analytics.numeric_columns(df):
        raise HTTPException(status_code=400, detail="ستون هدف باید عددی باشد.")
    if payload.direction not in ("at_least", "at_most"):
        raise HTTPException(status_code=400, detail="جهت هدف باید at_least یا at_most باشد.")
    existing = next(
        (record for record in workspace.list_records("kpi_targets", user["id"])
         if record["dataset_id"] == payload.dataset_id and record["metric_col"] == payload.metric_col),
        None,
    )
    if existing:
        return workspace.update_record("kpi_targets", existing["id"], payload.model_dump()) or existing
    return workspace.add_record("kpi_targets", {**payload.model_dump(), "owner_id": user["id"]})


@app.delete("/api/kpi-targets/{target_id}")
def delete_kpi_target(target_id: str, user: dict = User):
    _require_record("kpi_targets", target_id, user)
    workspace.delete_record("kpi_targets", target_id)
    return {"ok": True}


# ---------------------------------------------------------------- saved questions


@app.get("/api/saved-questions")
def list_saved_questions(dataset_id: str | None = None, user: dict = User):
    records = workspace.list_records("saved_questions", user["id"])
    return [record for record in records if not dataset_id or record["dataset_id"] == dataset_id]


@app.post("/api/saved-questions")
def create_saved_question(payload: SavedQuestionCreate, user: dict = User):
    _require_dataset(payload.dataset_id, user)
    if not payload.question.strip():
        raise HTTPException(status_code=400, detail="متن پرسش نمی‌تواند خالی باشد.")
    return workspace.add_record("saved_questions", {**payload.model_dump(), "question": payload.question.strip(), "owner_id": user["id"]})


@app.delete("/api/saved-questions/{question_id}")
def delete_saved_question(question_id: str, user: dict = User):
    _require_record("saved_questions", question_id, user)
    workspace.delete_record("saved_questions", question_id)
    return {"ok": True}


# ---------------------------------------------------------------- forecast and comments


@app.get("/api/datasets/{dataset_id}/forecast")
def forecast(dataset_id: str, metric_col: str, date_col: str, periods: int = 3, user: dict = User):
    _, df = _require_dataset(dataset_id, user)
    if periods < 1 or periods > 12:
        raise HTTPException(status_code=400, detail="تعداد دوره‌های پیش‌بینی باید بین ۱ تا ۱۲ باشد.")
    result = analytics.forecast_by_period(df, metric_col, date_col, periods)
    if not result["ok"]:
        raise HTTPException(status_code=400, detail=result["reason"])
    return result


@app.get("/api/comments")
def list_comments(dataset_id: str | None = None, user: dict = User):
    comments = workspace.list_records("comments", user["id"])
    return [comment for comment in comments if not dataset_id or comment["dataset_id"] == dataset_id]


@app.post("/api/comments")
def create_comment(payload: CommentCreate, user: dict = User):
    _require_dataset(payload.dataset_id, user)
    if not payload.body.strip() or not payload.author.strip():
        raise HTTPException(status_code=400, detail="نام و متن کامنت الزامی است.")
    return workspace.add_record("comments", {**payload.model_dump(), "body": payload.body.strip(), "author": payload.author.strip(), "owner_id": user["id"]})


# ---------------------------------------------------------------- datasets


@app.post("/api/datasets/upload", response_model=DatasetMeta)
async def upload_dataset(file: UploadFile = File(...), user: dict = User):
    content = bytearray()
    try:
        while chunk := await file.read(1024 * 1024):
            if len(content) + len(chunk) > datastore.MAX_FILE_SIZE:
                raise HTTPException(status_code=413, detail="حجم فایل بیش از سقف مجاز است.")
            content.extend(chunk)
    finally:
        await file.close()
    try:
        meta = datastore.save_upload(file.filename or "upload", content, owner_id=user["id"])
    except datastore.DatasetError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return meta


@app.get("/api/datasets", response_model=DatasetPage)
def list_datasets(limit: int = 50, offset: int = 0, user: dict = User):
    limit = max(1, min(limit, MAX_PAGE_SIZE))
    offset = max(0, offset)
    datasets = datastore.list_datasets(user["id"])
    return {"items": datasets[offset : offset + limit], "total": len(datasets), "limit": limit, "offset": offset}


@app.get("/api/datasets/{dataset_id}", response_model=DatasetDetail)
def get_dataset(dataset_id: str, user: dict = User):
    meta, df = _require_dataset(dataset_id, user)
    desc = analytics.describe(df)
    return {**meta, "preview": desc["preview"], "numeric_columns": desc["numeric_columns"], "date_columns": desc["date_columns"]}


@app.get("/api/datasets/{dataset_id}/insights", response_model=list[Insight])
def get_insights(dataset_id: str, user: dict = User):
    _, df = _require_dataset(dataset_id, user)
    return insights.generate_insights(df)


@app.delete("/api/datasets/{dataset_id}")
def delete_dataset(dataset_id: str, user: dict = User):
    _require_dataset(dataset_id, user)
    try:
        datastore.delete_dataset(dataset_id)
    except datastore.DatasetError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"ok": True, "removed": workspace.delete_dataset_records(dataset_id)}


# ---------------------------------------------------------------- ask


def _ask_response(parsed, **payload) -> AskResponse:
    """پاسخ سؤال را با فیلترهای شناسایی‌شده می‌سازد تا کلاینت بتواند آن‌ها را نشان دهد."""
    return AskResponse(
        filters=getattr(parsed, "filters", None) or {},
        group_col=getattr(parsed, "group_col", None),
        metric_col=getattr(parsed, "metric_col", None),
        **payload,
    )


@app.post("/api/ask", response_model=AskResponse)
def ask(payload: AskRequest, user: dict = User):
    if not payload.question or not payload.question.strip():
        raise HTTPException(status_code=400, detail="سؤال نمی‌تواند خالی باشد.")

    _, df = _require_dataset(payload.dataset_id, user)
    intent = nlu.parse_question(payload.question, df)

    # فیلترهای صریح (مثلاً از کلیک روی نمودار) بر فیلترهای استخراج‌شده از متن
    # اولویت دارند؛ سپس همهٔ فیلترها پیش از هر تحلیلی اعمال می‌شوند.
    if payload.filters:
        intent.filters = {**intent.filters, **payload.filters}

    if intent.filters:
        df = analytics.apply_filters(df, intent.filters)
        if df.empty:
            details = "، ".join(f"{col} = {value}" for col, value in intent.filters.items())
            return _ask_response(
                intent,
                ok=False,
                intent=intent.kind,
                answer=f"هیچ ردیفی با این فیلتر پیدا نشد ({details}). فیلتر را تغییر دهید.",
            )

    if intent.kind == "aggregate":
        value = analytics.aggregate_column(df, intent.metric_col, intent.func)
        label = analytics.FA_FUNC_LABEL.get(intent.func, intent.func)
        answer = f"{label} «{intent.metric_col}» برابر است با {analytics._fmt(value)}."
        return _ask_response(intent, ok=True, intent=intent.kind, answer=answer)

    if intent.kind == "groupby":
        result = analytics.groupby_aggregate(
            df, intent.metric_col, intent.group_col, intent.func,
            top_n=intent.top_n, ascending=intent.ascending,
        )
        label = analytics.FA_FUNC_LABEL.get(intent.func, intent.func)
        top_row = result.iloc[0] if not result.empty else None
        rank_word = "کمترین" if intent.ascending else "بیشترین"
        if top_row is not None:
            answer = (
                f"{label} «{intent.metric_col}» به تفکیک «{intent.group_col}»: "
                f"{rank_word} مقدار مربوط به «{top_row[intent.group_col]}» با "
                f"{analytics._fmt(top_row[intent.metric_col])} است."
            )
        else:
            answer = "داده‌ای برای این گروه‌بندی پیدا نشد."
        return _ask_response(
            intent,
            ok=True,
            intent=intent.kind,
            answer=answer,
            table=result.to_dict(orient="records"),
            chart={
                "type": "bar",
                "labels": [str(x) for x in result[intent.group_col].tolist()],
                "series": [{"name": label, "data": [float(x) for x in result[intent.metric_col].tolist()]}],
            },
        )

    if intent.kind == "explain_change":
        result = analytics.explain_change(df, intent.metric_col, intent.group_col, intent.date_col)
        if not result["ok"]:
            return _ask_response(intent, ok=False, intent=intent.kind, answer=result["reason"])
        return _ask_response(
            intent,
            ok=True,
            intent=intent.kind,
            answer=result["narrative"],
            table=result["breakdown"],
            chart=result["chart"],
        )

    if intent.kind == "trend":
        result = analytics.trend_by_period(df, intent.metric_col, intent.date_col, intent.func)
        label = analytics.FA_FUNC_LABEL.get(intent.func, intent.func)
        data = result["series"][0]["data"]
        if len(data) >= 2:
            change = data[-1] - data[0]
            direction = "رشد" if change > 0 else ("افت" if change < 0 else "ثبات")
            answer = (
                f"روند {label} «{intent.metric_col}» از {result['labels'][0]} تا {result['labels'][-1]}: "
                f"{direction} به میزان {analytics._fmt(abs(change))}."
            )
        else:
            answer = f"روند {label} «{intent.metric_col}» محاسبه شد."
        return _ask_response(intent, ok=True, intent=intent.kind, answer=answer, chart=result)

    desc = analytics.describe(df)
    cols = "، ".join(desc["columns"])
    answer = (
        "متوجه نشدم دقیقاً کدام ستون یا سنجه مدنظرتان است. "
        f"ستون‌های موجود در این دیتاست: {cols}. "
        "می‌توانید مثلاً بپرسید «مجموع فروش به تفکیک محصول چقدر است؟» یا "
        "«چرا فروش کاهش پیدا کرد؟»."
    )
    return _ask_response(intent, ok=False, intent="fallback", answer=answer)


# لندینگ‌پیج استاتیک (اختیاری) در /landing سرو می‌شود؛ باید پیش از mount ریشه ثبت شود.
if LANDING_DIR.exists():
    app.mount("/landing", StaticFiles(directory=str(LANDING_DIR), html=True), name="landing")

# فرانت‌اند استاتیک (بدون build) را از همین بک‌اند سرو می‌کند تا نیازی به تنظیم
# آدرس/CORS جداگانه برای اجرای محلی نباشد. باید بعد از همه‌ی مسیرهای /api بیاید.
if FRONTEND_DIR.exists():
    app.mount("/", StaticFiles(directory=str(FRONTEND_DIR), html=True), name="frontend")

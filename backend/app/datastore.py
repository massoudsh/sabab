"""ذخیره‌سازی پایدار دیتاست‌ها: متادیتا در SQLite و داده در Parquet.

پیش‌تر دیتاست‌ها با ``pickle`` ذخیره می‌شدند؛ خواندن pickle یعنی اجرای کد
دلخواه، پس هر کسی که به پوشهٔ داده دسترسی داشت می‌توانست کد اجرا کند. این نسخه
داده را Parquet و متادیتا را در SQLite نگه می‌دارد: امن‌تر است و نوشتن/حذف
متادیتا تراکنشی انجام می‌شود.

اگر ``CHERA_ENCRYPTION_KEY`` تنظیم شود، بایت‌های Parquet پیش از نوشتن با Fernet
رمز می‌شوند (رمزنگاری در حالت سکون).
"""
from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import sqlite3
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

import pandas as pd

DEFAULT_DATA_DIR = Path(__file__).resolve().parent.parent / "data"
DATA_DIR = Path(os.environ.get("CHERA_DATA_DIR") or DEFAULT_DATA_DIR)
DATA_DIR.mkdir(parents=True, exist_ok=True)

# فقط برای مهاجرت یک‌بارهٔ داده‌های قدیمی.
MANIFEST_PATH = DATA_DIR / "manifest.json"

MAX_ROWS = 200_000  # سقف امن برای پردازش در حافظه
MAX_FILE_SIZE = 25 * 1024 * 1024  # 25MB


class DatasetError(Exception):
    pass


def _db_path() -> Path:
    return Path(DATA_DIR) / "chera.db"


def _files_dir() -> Path:
    path = Path(DATA_DIR) / "datasets"
    path.mkdir(parents=True, exist_ok=True)
    return path


@contextmanager
def _db() -> Iterator[sqlite3.Connection]:
    connection = sqlite3.connect(_db_path(), timeout=30)
    connection.row_factory = sqlite3.Row
    try:
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS datasets (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                uploaded_at TEXT NOT NULL,
                rows INTEGER NOT NULL,
                columns TEXT NOT NULL,
                original_rows INTEGER NOT NULL,
                truncated INTEGER NOT NULL DEFAULT 0,
                owner_id TEXT,
                workspace_id TEXT,
                storage TEXT NOT NULL DEFAULT 'parquet',
                source TEXT
            )
            """
        )
        yield connection
        connection.commit()
    finally:
        connection.close()


def encryption_enabled() -> bool:
    return bool(os.environ.get("CHERA_ENCRYPTION_KEY"))


def _fernet():
    raw = os.environ.get("CHERA_ENCRYPTION_KEY")
    if not raw:
        raise DatasetError("کلید رمزنگاری تنظیم نشده است.")
    from cryptography.fernet import Fernet

    key = base64.urlsafe_b64encode(hashlib.sha256(raw.encode("utf-8")).digest())
    return Fernet(key)


def _write_frame(dataset_id: str, df: pd.DataFrame) -> str:
    buffer = io.BytesIO()
    df.to_parquet(buffer, index=False)
    payload = buffer.getvalue()
    storage = "parquet"
    if encryption_enabled():
        payload = _fernet().encrypt(payload)
        storage = "fernet"
    path = _files_dir() / f"{dataset_id}.parquet"
    temporary = path.with_suffix(".parquet.tmp")
    temporary.write_bytes(payload)
    os.replace(temporary, path)
    return storage


def _read_frame(dataset_id: str, storage: str) -> pd.DataFrame:
    path = _files_dir() / f"{dataset_id}.parquet"
    if not path.exists():
        raise DatasetError("فایل ذخیره‌شده‌ی دیتاست در دسترس نیست.")
    payload = path.read_bytes()
    if storage == "fernet":
        if not encryption_enabled():
            raise DatasetError("این دیتاست رمزنگاری شده است؛ کلید رمزنگاری تنظیم نشده.")
        payload = _fernet().decrypt(payload)
    return pd.read_parquet(io.BytesIO(payload))


def _normalize_columns(df: pd.DataFrame) -> pd.DataFrame:
    names, used = [], set()
    for column in df.columns:
        base = str(column).strip() or "ستون"
        name = base
        suffix = 2
        while name in used:
            name = f"{base}_{suffix}"
            suffix += 1
        used.add(name)
        names.append(name)
    df.columns = names
    return df


def _prepare(df: pd.DataFrame) -> tuple[pd.DataFrame, int]:
    original_rows = len(df)
    if df.shape[0] > MAX_ROWS:
        df = df.head(MAX_ROWS)
    return _normalize_columns(df), original_rows


def _meta_from_row(row: sqlite3.Row) -> dict:
    return {
        "id": row["id"],
        "name": row["name"],
        "uploaded_at": row["uploaded_at"],
        "rows": int(row["rows"]),
        "columns": json.loads(row["columns"]),
        "original_rows": int(row["original_rows"]),
        "truncated": bool(row["truncated"]),
        "owner_id": row["owner_id"],
        "workspace_id": row["workspace_id"],
        "storage": row["storage"],
        "source": row["source"],
    }


def _read_tabular(filename: str, content: bytes) -> pd.DataFrame:
    suffix = Path(filename).suffix.lower()
    buf = io.BytesIO(content)
    if suffix in (".csv", ".tsv"):
        sep = "\t" if suffix == ".tsv" else None
        for encoding in ("utf-8-sig", "utf-8", "cp1256", "latin-1"):
            try:
                buf.seek(0)
                return pd.read_csv(buf, sep=sep, engine="python", encoding=encoding)
            except (UnicodeDecodeError, pd.errors.ParserError):
                continue
        raise DatasetError("خواندن فایل CSV ممکن نشد؛ انکودینگ فایل را بررسی کنید.")
    if suffix in (".xlsx", ".xls"):
        try:
            return pd.read_excel(buf)
        except Exception as exc:  # noqa: BLE001
            raise DatasetError("خواندن فایل اکسل ممکن نشد؛ قالب و سلامت فایل را بررسی کنید.") from exc
    raise DatasetError("فرمت فایل پشتیبانی نمی‌شود. فقط CSV یا Excel (xlsx) مجاز است.")


def _insert(dataset_id: str, name: str, df: pd.DataFrame, original_rows: int, storage: str, owner_id, workspace_id, source) -> dict:
    meta = {
        "id": dataset_id,
        "name": name,
        "uploaded_at": datetime.now(UTC).isoformat(),
        "rows": int(df.shape[0]),
        "columns": list(df.columns),
        "original_rows": original_rows,
        "truncated": original_rows > MAX_ROWS,
        "owner_id": owner_id,
        "workspace_id": workspace_id,
        "storage": storage,
        "source": source,
    }
    with _db() as connection:
        connection.execute(
            "INSERT INTO datasets (id, name, uploaded_at, rows, columns, original_rows, truncated, owner_id, workspace_id, storage, source) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (
                meta["id"], meta["name"], meta["uploaded_at"], meta["rows"],
                json.dumps(meta["columns"], ensure_ascii=False), meta["original_rows"],
                int(meta["truncated"]), owner_id, workspace_id, storage, source,
            ),
        )
    return meta


def _store(dataset_id: str, name: str, df: pd.DataFrame, original_rows: int, owner_id, workspace_id, source) -> dict:
    storage = _write_frame(dataset_id, df)
    return _insert(dataset_id, name, df, original_rows, storage, owner_id, workspace_id, source)


def save_upload(filename: str, content: bytes, owner_id: str | None = None, workspace_id: str | None = None) -> dict:
    if len(content) > MAX_FILE_SIZE:
        raise DatasetError("حجم فایل بیش از سقف مجاز (۲۵ مگابایت) است.")
    df = _read_tabular(filename, content)
    if df.empty:
        raise DatasetError("فایل خالی است یا هیچ سطر معتبری ندارد.")
    df, original_rows = _prepare(df)
    return _store(uuid.uuid4().hex[:12], filename, df, original_rows, owner_id, workspace_id or owner_id, "file")


def replace_data(dataset_id: str, df: pd.DataFrame, source: str | None = None) -> dict:
    """محتوای یک دیتاست را جایگزین می‌کند (همگام‌سازی منبع داده)."""
    meta = get_meta(dataset_id)
    if not meta:
        raise DatasetError("دیتاست پیدا نشد.")
    if df.empty:
        raise DatasetError("منبع داده هیچ سطر معتبری برنگرداند.")
    df, original_rows = _prepare(df)
    storage = _write_frame(dataset_id, df)
    uploaded_at = datetime.now(UTC).isoformat()
    with _db() as connection:
        connection.execute(
            "UPDATE datasets SET uploaded_at=?, rows=?, columns=?, original_rows=?, truncated=?, storage=?, source=? WHERE id=?",
            (
                uploaded_at, int(df.shape[0]), json.dumps(list(df.columns), ensure_ascii=False),
                original_rows, int(original_rows > MAX_ROWS), storage, source or meta.get("source"), dataset_id,
            ),
        )
    return get_meta(dataset_id)


def list_datasets(workspace_id: str | None = None, owner_id: str | None = None) -> list[dict]:
    """دیتاست‌های قابل‌مشاهده برای یک فضای کاری؛ رکوردهای مالک‌دار هم دیده می‌شوند."""
    with _db() as connection:
        if workspace_id is None and owner_id is None:
            rows = connection.execute("SELECT * FROM datasets ORDER BY uploaded_at DESC").fetchall()
        else:
            rows = connection.execute(
                "SELECT * FROM datasets WHERE workspace_id = ? OR owner_id = ? ORDER BY uploaded_at DESC",
                (workspace_id or owner_id, owner_id or workspace_id),
            ).fetchall()
    return [_meta_from_row(row) for row in rows]


def get_meta(dataset_id: str) -> dict | None:
    with _db() as connection:
        row = connection.execute("SELECT * FROM datasets WHERE id = ?", (dataset_id,)).fetchone()
    return _meta_from_row(row) if row else None


def load_dataframe(dataset_id: str) -> pd.DataFrame:
    meta = get_meta(dataset_id)
    if not meta:
        raise DatasetError("دیتاست پیدا نشد.")
    return _read_frame(dataset_id, meta["storage"])


def delete_dataset(dataset_id: str) -> None:
    with _db() as connection:
        deleted = connection.execute("DELETE FROM datasets WHERE id = ?", (dataset_id,)).rowcount
    if not deleted:
        raise DatasetError("دیتاست پیدا نشد.")
    path = _files_dir() / f"{dataset_id}.parquet"
    if path.exists():
        path.unlink()


def claim_legacy_datasets(owner_id: str) -> int:
    """دیتاست‌های بدون مالک را به نخستین حساب کاربری منتقل می‌کند."""
    with _db() as connection:
        updated = connection.execute(
            "UPDATE datasets SET owner_id = ?, workspace_id = ? WHERE owner_id IS NULL",
            (owner_id, owner_id),
        ).rowcount
    return int(updated)


def migrate_legacy_pickles() -> int:
    """مهاجرت یک‌بارهٔ pickle و manifest.json قدیمی به Parquet/SQLite.

    عمداً خودکار اجرا نمی‌شود: خواندن pickle باید تصمیم صریح اپراتور باشد.
    """
    manifest = {}
    if MANIFEST_PATH.exists():
        manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    migrated = 0
    for dataset_id, meta in manifest.items():
        if get_meta(dataset_id):
            continue
        pickle_path = Path(DATA_DIR) / f"{dataset_id}.pkl"
        if not pickle_path.exists():
            continue
        df, original_rows = _prepare(pd.read_pickle(pickle_path))
        _store(dataset_id, meta.get("name", dataset_id), df, original_rows, meta.get("owner_id"), meta.get("workspace_id"), "legacy-pickle")
        pickle_path.unlink()
        migrated += 1
    return migrated

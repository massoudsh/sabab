"""اتصال به منابع دادهٔ بیرونی: URL CSV، Google Sheets عمومی و (اختیاری) SQL.

هر connector یک DataFrame برمی‌گرداند و سپس ``datastore.replace_data`` محتوای
دیتاست را با آن جایگزین می‌کند. برای جلوگیری از SSRF، فقط http/https مجاز است و
میزبان‌هایی که به آدرس‌های خصوصی/لوپ‌بک/لینک-لوکال resolve می‌شوند رد می‌شوند
(با ``CHERA_ALLOW_PRIVATE_HOSTS=1`` برای توسعهٔ محلی می‌توان این را باز کرد).

اتصال SQL نیازمند SQLAlchemy است و فقط اگر ``CHERA_ALLOW_SQL_CONNECTOR=1`` باشد
فعال می‌شود.
"""
from __future__ import annotations

import io
import ipaddress
import os
import socket
import urllib.parse
import urllib.request

import pandas as pd

MAX_DOWNLOAD = 25 * 1024 * 1024

KINDS = ("file", "url_csv", "google_sheets", "sql")


class ConnectorError(Exception):
    pass


def _check_url(url: str) -> str:
    parsed = urllib.parse.urlparse(url or "")
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ConnectorError("نشانی منبع باید http یا https معتبر باشد.")
    if os.environ.get("CHERA_ALLOW_PRIVATE_HOSTS", "") == "1":
        return url
    try:
        infos = socket.getaddrinfo(parsed.hostname, parsed.port or (443 if parsed.scheme == "https" else 80))
    except OSError as exc:
        raise ConnectorError("نام میزبان منبع پیدا نشد.") from exc
    for info in infos:
        address = ipaddress.ip_address(info[4][0])
        if address.is_private or address.is_loopback or address.is_link_local or address.is_reserved or address.is_multicast:
            raise ConnectorError("اتصال به آدرس‌های خصوصی یا محلی مجاز نیست.")
    return url


def _download(url: str) -> bytes:
    _check_url(url)
    request = urllib.request.Request(url, headers={"User-Agent": "Chera/1.0"})
    with urllib.request.urlopen(request, timeout=20) as response:  # noqa: S310 - پس از اعتبارسنجی میزبان
        data = response.read(MAX_DOWNLOAD + 1)
    if len(data) > MAX_DOWNLOAD:
        raise ConnectorError("حجم دادهٔ منبع بیش از سقف مجاز است.")
    return data


def google_sheets_url(sheet_id: str, gid: str | None = None) -> str:
    if not sheet_id.strip():
        raise ConnectorError("شناسهٔ Google Sheet الزامی است.")
    suffix = f"&gid={gid}" if gid else ""
    return f"https://docs.google.com/spreadsheets/d/{sheet_id.strip()}/export?format=csv{suffix}"


def fetch(kind: str, config: dict) -> pd.DataFrame:
    config = config or {}
    if kind == "url_csv":
        url = config.get("url", "")
        payload = _download(url)
        for encoding in ("utf-8-sig", "utf-8", "cp1256", "latin-1"):
            try:
                return pd.read_csv(io.BytesIO(payload), encoding=encoding)
            except (UnicodeDecodeError, pd.errors.ParserError):
                continue
        raise ConnectorError("خواندن CSV منبع ممکن نشد.")

    if kind == "google_sheets":
        url = google_sheets_url(config.get("sheet_id", ""), config.get("gid"))
        payload = _download(url)
        return pd.read_csv(io.BytesIO(payload))

    if kind == "sql":
        if os.environ.get("CHERA_ALLOW_SQL_CONNECTOR", "") != "1":
            raise ConnectorError("اتصال SQL غیرفعال است.")
        try:
            from sqlalchemy import create_engine
        except ImportError as exc:  # pragma: no cover - وابستگی اختیاری
            raise ConnectorError("برای اتصال SQL باید SQLAlchemy نصب باشد.") from exc
        engine = create_engine(config["url"])
        return pd.read_sql_query(config["query"], engine)

    raise ConnectorError("نوع اتصال پشتیبانی نمی‌شود.")


def validate_config(kind: str, config: dict) -> None:
    if kind not in KINDS:
        raise ConnectorError("نوع اتصال پشتیبانی نمی‌شود.")
    if kind == "file":
        return
    if kind == "url_csv" and not (config or {}).get("url"):
        raise ConnectorError("نشانی CSV الزامی است.")
    if kind == "google_sheets" and not (config or {}).get("sheet_id"):
        raise ConnectorError("شناسهٔ Google Sheet الزامی است.")
    if kind == "sql" and not ({"url", "query"} <= set((config or {}).keys())):
        raise ConnectorError("اتصال SQL به url و query نیاز دارد.")

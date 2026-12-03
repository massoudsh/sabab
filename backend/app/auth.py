"""احراز هویت سبک با رمز عبور و توکن نشست، بدون وابستگی خارجی.

رمزها با ``hashlib.scrypt`` (استاندارد پایتون) هش می‌شوند و توکن نشست فقط به
صورت هش SHA-256 روی دیسک ذخیره می‌شود، بنابراین نشت فایل داده توکن قابل‌استفاده
نمی‌دهد. این لایه برای استقرار تک‌سروری کافی است؛ برای SSO سازمانی باید با یک
سرویس هویت بیرونی جایگزین شود.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import secrets
from datetime import datetime, timedelta, timezone

from . import datastore, workspace

SESSION_DAYS = int(os.environ.get("CHERA_SESSION_DAYS", "14"))
MIN_PASSWORD_LENGTH = 8

# پارامترهای scrypt: 16 مگابایت حافظه و حدود ۵۰ میلی‌ثانیه در هر هش.
_SCRYPT_N = 2**14
_SCRYPT_R = 8
_SCRYPT_P = 1


class AuthError(Exception):
    """خطای قابل نمایش به کاربر (اعتبارسنجی یا تکراری بودن ایمیل)."""


def hash_password(password: str) -> str:
    if len(password or "") < MIN_PASSWORD_LENGTH:
        raise AuthError(f"رمز عبور باید حداقل {MIN_PASSWORD_LENGTH} کاراکتر باشد.")
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(
        password.encode("utf-8"), salt=salt, n=_SCRYPT_N, r=_SCRYPT_R, p=_SCRYPT_P, dklen=32
    )
    return f"scrypt${_SCRYPT_N}${_SCRYPT_R}${_SCRYPT_P}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, n, r, p, salt_hex, digest_hex = stored.split("$")
        if scheme != "scrypt":
            return False
        digest = hashlib.scrypt(
            (password or "").encode("utf-8"),
            salt=bytes.fromhex(salt_hex),
            n=int(n),
            r=int(r),
            p=int(p),
            dklen=32,
        )
        return hmac.compare_digest(digest.hex(), digest_hex)
    except (ValueError, TypeError):
        return False


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def public_user(user: dict) -> dict:
    """کاربر بدون فیلد حساس، برای ارسال به کلاینت."""
    return {"id": user["id"], "email": user["email"], "name": user["name"]}


def register(email: str, name: str, password: str) -> tuple[dict, str]:
    email = (email or "").strip().lower()
    name = (name or "").strip()
    if "@" not in email:
        raise AuthError("ایمیل معتبر وارد کنید.")
    if not name:
        raise AuthError("نام نمایشی الزامی است.")
    if workspace.find_record("users", lambda user: user["email"] == email):
        raise AuthError("این ایمیل قبلاً ثبت شده است.")
    is_first_user = not workspace.list_records("users")
    user = workspace.add_record(
        "users",
        {"email": email, "name": name, "password_hash": hash_password(password)},
    )
    if is_first_user:
        # داده‌های ایجادشده پیش از فعال‌شدن احراز هویت به نخستین حساب منتقل
        # می‌شوند تا در دسترس بمانند و در دسترس دیگران قرار نگیرند.
        workspace.claim_legacy_records(user["id"])
        datastore.claim_legacy_datasets(user["id"])
    return user, create_session(user["id"])


def authenticate(email: str, password: str) -> tuple[dict, str]:
    email = (email or "").strip().lower()
    user = workspace.find_record("users", lambda item: item["email"] == email)
    if not user or not verify_password(password, user["password_hash"]):
        raise AuthError("ایمیل یا رمز عبور نادرست است.")
    return user, create_session(user["id"])


def create_session(user_id: str) -> str:
    token = secrets.token_urlsafe(32)
    expires_at = datetime.now(timezone.utc) + timedelta(days=SESSION_DAYS)
    workspace.add_record(
        "sessions",
        {"user_id": user_id, "token_hash": _token_hash(token), "expires_at": expires_at.isoformat()},
    )
    return token


def user_for_token(token: str | None) -> dict | None:
    if not token:
        return None
    wanted = _token_hash(token)
    now = datetime.now(timezone.utc)
    for session in workspace.list_records("sessions"):
        if not hmac.compare_digest(session["token_hash"], wanted):
            continue
        if datetime.fromisoformat(session["expires_at"]) < now:
            workspace.delete_record("sessions", session["id"])
            return None
        return workspace.get_record("users", session["user_id"])
    return None


def logout(token: str | None) -> None:
    if not token:
        return
    wanted = _token_hash(token)
    for session in workspace.list_records("sessions"):
        if hmac.compare_digest(session["token_hash"], wanted):
            workspace.delete_record("sessions", session["id"])
            return

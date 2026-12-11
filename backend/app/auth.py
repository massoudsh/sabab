"""احراز هویت، فضای کاری و نقش‌ها، بدون وابستگی خارجی.

رمزها با ``hashlib.scrypt`` هش می‌شوند و توکن نشست فقط به‌صورت هش SHA-256 روی
دیسک ذخیره می‌شود؛ نشت فایل داده توکن قابل‌استفاده نمی‌دهد. هر کاربر عضو یک
«فضای کاری» است و داده‌هایش با ``workspace_id`` جدا می‌شوند. نقش‌ها:

- ``admin``  — مالک فضای کاری؛ مدیریت اعضا و مشاهدهٔ audit log.
- ``member`` — خواندن و نوشتن دادهٔ فضای کاری.
- ``viewer`` — فقط خواندن.

برای SSO سازمانی این لایه باید با یک سرویس هویت بیرونی جایگزین شود.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import secrets
from datetime import UTC, datetime, timedelta

from . import datastore, workspace

SESSION_DAYS = int(os.environ.get("CHERA_SESSION_DAYS", "14"))
MIN_PASSWORD_LENGTH = 8
ROLES = ("admin", "member", "viewer")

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
    return {
        "id": user["id"],
        "email": user["email"],
        "name": user["name"],
        "role": user.get("role", "member"),
        "workspace_id": user.get("workspace_id") or user["id"],
    }


def create_workspace(owner_id: str, name: str) -> dict:
    return workspace.add_record(
        "workspaces",
        {
            "name": name,
            "owner_id": owner_id,
            "invite_code": secrets.token_urlsafe(12),
        },
    )


def workspace_of(user: dict) -> dict | None:
    return workspace.get_record("workspaces", user.get("workspace_id") or "")


def _ensure_workspace(user: dict) -> dict:
    """کاربران قدیمی (بدون فضای کاری) را به یک فضای کاری اختصاصی منتقل می‌کند."""
    if user.get("workspace_id"):
        return user
    created = create_workspace(user["id"], f"فضای کاری {user['name']}")
    updated = workspace.update_record(
        "users", user["id"], {"workspace_id": created["id"], "role": user.get("role", "admin")}
    )
    return updated or {**user, "workspace_id": created["id"], "role": user.get("role", "admin")}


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
    created_workspace = create_workspace("", f"فضای کاری {name}")
    user = workspace.add_record(
        "users",
        {
            "email": email,
            "name": name,
            "password_hash": hash_password(password),
            "workspace_id": created_workspace["id"],
            "role": "admin",
        },
    )
    workspace.update_record("workspaces", created_workspace["id"], {"owner_id": user["id"]})
    if is_first_user:
        workspace.claim_legacy_records(user["id"])
        datastore.claim_legacy_datasets(user["id"])
        workspace.update_record("users", user["id"], {"role": "admin"})
    return user, create_session(user["id"])


def authenticate(email: str, password: str) -> tuple[dict, str]:
    email = (email or "").strip().lower()
    user = workspace.find_record("users", lambda item: item["email"] == email)
    if not user or not verify_password(password, user["password_hash"]):
        raise AuthError("ایمیل یا رمز عبور نادرست است.")
    user = _ensure_workspace(user)
    return user, create_session(user["id"])


def create_session(user_id: str) -> str:
    token = secrets.token_urlsafe(32)
    expires_at = datetime.now(UTC) + timedelta(days=SESSION_DAYS)
    workspace.add_record(
        "sessions",
        {"user_id": user_id, "token_hash": _token_hash(token), "expires_at": expires_at.isoformat()},
    )
    return token


def user_for_token(token: str | None) -> dict | None:
    if not token:
        return None
    wanted = _token_hash(token)
    now = datetime.now(UTC)
    for session in workspace.list_records("sessions"):
        if not hmac.compare_digest(session["token_hash"], wanted):
            continue
        if datetime.fromisoformat(session["expires_at"]) < now:
            workspace.delete_record("sessions", session["id"])
            return None
        user = workspace.get_record("users", session["user_id"])
        return _ensure_workspace(user) if user else None
    return None


def logout(token: str | None) -> None:
    if not token:
        return
    wanted = _token_hash(token)
    for session in workspace.list_records("sessions"):
        if hmac.compare_digest(session["token_hash"], wanted):
            workspace.delete_record("sessions", session["id"])
            return


def rotate_invite(workspace_id: str) -> str:
    code = secrets.token_urlsafe(12)
    workspace.update_record("workspaces", workspace_id, {"invite_code": code})
    return code


def join_workspace(user: dict, code: str, role: str = "member") -> dict:
    if role not in ("member", "viewer"):
        role = "member"
    target = workspace.find_record("workspaces", lambda item: item.get("invite_code") == (code or "").strip())
    if not target:
        raise AuthError("کد دعوت معتبر نیست.")
    if target["id"] == user.get("workspace_id"):
        raise AuthError("شما از قبل عضو این فضای کاری هستید.")
    updated = workspace.update_record("users", user["id"], {"workspace_id": target["id"], "role": role})
    return updated or user


def list_members(workspace_id: str) -> list[dict]:
    return [public_user(user) for user in workspace.list_records("users") if (user.get("workspace_id") or user["id"]) == workspace_id]


def set_role(workspace_id: str, user_id: str, role: str) -> dict:
    if role not in ROLES:
        raise AuthError("نقش نامعتبر است.")
    user = workspace.get_record("users", user_id)
    if not user or (user.get("workspace_id") or user["id"]) != workspace_id:
        raise AuthError("کاربر در این فضای کاری نیست.")
    workspace_record = workspace.get_record("workspaces", workspace_id) or {}
    if workspace_record.get("owner_id") == user_id and role != "admin":
        raise AuthError("نقش مالک فضای کاری قابل تغییر نیست.")
    return workspace.update_record("users", user_id, {"role": role}) or user


def remove_member(workspace_id: str, user_id: str) -> None:
    user = workspace.get_record("users", user_id)
    if not user or (user.get("workspace_id") or user["id"]) != workspace_id:
        raise AuthError("کاربر در این فضای کاری نیست.")
    workspace_record = workspace.get_record("workspaces", workspace_id) or {}
    if workspace_record.get("owner_id") == user_id:
        raise AuthError("مالک فضای کاری حذف نمی‌شود.")
    created = create_workspace(user_id, f"فضای کاری {user['name']}")
    workspace.update_record("workspaces", created["id"], {"owner_id": user_id})
    workspace.update_record("users", user_id, {"workspace_id": created["id"], "role": "admin"})

"""Authentication, password hashing, session management, and CSRF helpers."""

from __future__ import annotations

import hmac
import secrets
from functools import wraps
from typing import Any, Callable

from flask import jsonify, redirect, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from database.db import db
from models.entities import VALID_USER_ROLES, ValidationError, require_non_empty, validate_email

def hash_password(password: str) -> str:
    return generate_password_hash(password, method="pbkdf2:sha256")

def verify_password(password_hash: str, password: str) -> bool:
    return check_password_hash(password_hash, password)

def ensure_csrf_token() -> str:
    token = session.get("csrf_token")
    if not token:
        token = secrets.token_urlsafe(32)
        session["csrf_token"] = token
    return token

def verify_csrf_token() -> bool:
    expected = session.get("csrf_token")
    if not expected:
        return False
    provided = request.headers.get("X-CSRF-Token") or request.form.get("csrf_token")
    if not provided and request.is_json:
        body = request.get_json(silent=True) or {}
        if isinstance(body, dict):
            provided = body.get("csrf_token")
    if not provided:
        return False
    return hmac.compare_digest(str(expected), str(provided))

def get_current_user() -> dict[str, Any] | None:
    user_id = session.get("user_id")
    if not user_id:
        return None
    user = db.fetchone(
        "SELECT id, username, email, full_name, role, is_active, created_at FROM users WHERE id = ?",
        (user_id,),
    )
    if not user or not user["is_active"]:
        session.clear()
        return None
    return user

def authenticate_user(identifier: str, password: str) -> dict[str, Any] | None:
    ident = str(identifier or "").strip().lower()
    if not ident or not password:
        return None
    user = db.fetchone(
        """
        SELECT id, username, email, full_name, password_hash, role, is_active
        FROM users
        WHERE lower(email) = ? OR lower(username) = ?
        """,
        (ident, ident),
    )
    if not user or not user["is_active"]:
        return None
    if not verify_password(user["password_hash"], password):
        return None
    return {
        "id": user["id"],
        "username": user["username"],
        "email": user["email"],
        "full_name": user["full_name"],
        "role": user["role"],
    }

def create_user(username: str, email: str, full_name: str, password: str, role: str = "staff") -> int:
    uname = require_non_empty(username, "Username", 64).lower()
    mail = validate_email(email, required=True)
    name = require_non_empty(full_name, "Full name", 120)
    if len(password or "") < 8:
        raise ValidationError("Password must be at least 8 characters long.")
    if role not in VALID_USER_ROLES:
        raise ValidationError(f"Role must be one of: {', '.join(VALID_USER_ROLES)}.")
    pw_hash = hash_password(password)
    return db.insert(
        """
        INSERT INTO users (username, email, full_name, password_hash, role, is_active)
        VALUES (?, ?, ?, ?, ?, 1)
        """,
        (uname, mail, name, pw_hash, role),
    )

def login_required(fn: Callable[..., Any]) -> Callable[..., Any]:
    @wraps(fn)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        user = get_current_user()
        if not user:
            if request.path.startswith("/api/"):
                return jsonify({"error": "Authentication required."}), 401
            return redirect(url_for("auth.login_page", next=request.path))
        return fn(*args, **kwargs)

    return wrapper

def roles_required(*allowed_roles: str) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    def decorator(fn: Callable[..., Any]) -> Callable[..., Any]:
        @wraps(fn)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            user = get_current_user()
            if not user:
                return jsonify({"error": "Authentication required."}), 401
            if user["role"] not in allowed_roles:
                return jsonify({"error": "Insufficient permissions for this operation."}), 403
            return fn(*args, **kwargs)

        return wrapper

    return decorator

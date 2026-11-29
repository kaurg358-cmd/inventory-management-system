"""Authentication routes (login, logout, CSRF/session inspection)."""

from __future__ import annotations

from flask import Blueprint, jsonify, redirect, render_template, request, session, url_for

from services.auth_service import (
    authenticate_user,
    ensure_csrf_token,
    get_current_user,
    verify_csrf_token,
)

auth_bp = Blueprint("auth", __name__)

@auth_bp.route("/login", methods=["GET", "POST"])
def login_page():
    if get_current_user():
        return redirect(url_for("web.dashboard"))

    csrf_token = ensure_csrf_token()
    error = None
    if request.method == "POST":
        if not verify_csrf_token():
            error = "Session expired or invalid CSRF token. Please try again."
        else:
            identifier = request.form.get("identifier", "")
            password = request.form.get("password", "")
            user = authenticate_user(identifier, password)
            if not user:
                error = "Invalid email/username or password."
            else:
                session.clear()
                session.permanent = True
                session["user_id"] = user["id"]
                ensure_csrf_token()
                next_url = request.args.get("next") or url_for("web.dashboard")
                if not next_url.startswith("/"):
                    next_url = url_for("web.dashboard")
                return redirect(next_url)

    return render_template("login.html", error=error, csrf_token=csrf_token)

@auth_bp.route("/logout", methods=["POST"])
def logout():
    if not verify_csrf_token():
        return jsonify({"error": "Invalid CSRF token."}), 403
    session.clear()
    if request.is_json:
        return jsonify({"ok": True})
    return redirect(url_for("auth.login_page"))

@auth_bp.route("/api/auth/login", methods=["POST"])
def api_login():
    if not verify_csrf_token():
        return jsonify({"error": "Invalid or missing CSRF token."}), 403
    data = request.get_json(silent=True) or {}
    user = authenticate_user(data.get("identifier", ""), data.get("password", ""))
    if not user:
        return jsonify({"error": "Invalid email/username or password."}), 401
    session.clear()
    session.permanent = True
    session["user_id"] = user["id"]
    token = ensure_csrf_token()
    return jsonify({"user": user, "csrf_token": token})

@auth_bp.route("/api/auth/me", methods=["GET"])
def api_me():
    token = ensure_csrf_token()
    user = get_current_user()
    if not user:
        return jsonify({"authenticated": False, "csrf_token": token}), 401
    return jsonify({"authenticated": True, "user": user, "csrf_token": token})

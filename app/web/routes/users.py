from __future__ import annotations

from flask import redirect, request, url_for

from app.db import SessionLocal
from app.services.user_context import set_active_user
from app.web.routes.common import _safe_back_url


def register(app):
    @app.post("/users/switch")
    def users_switch():
        db = SessionLocal()
        try:
            raw_user_id = (request.form.get("user_id") or "").strip()
            try:
                user_id = int(raw_user_id)
            except (TypeError, ValueError):
                user_id = 0
            if user_id > 0:
                set_active_user(db, user_id)
            next_url = request.form.get("next") or request.referrer or url_for("jobs_list")
            return redirect(_safe_back_url(next_url))
        finally:
            db.close()

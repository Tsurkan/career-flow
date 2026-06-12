import os
import secrets
from pathlib import Path
from urllib.parse import urlparse

from flask import (
    Flask,
    Response,
    abort,
    g,
    redirect,
    render_template,
    request,
    send_from_directory,
    session,
    url_for,
)

from app.config import settings
from app.db import SessionLocal, init_db
from app.logging_config import configure_logging
from app.services.runtime_filters import apply_runtime_filter_terms
from app.services.source_catalog import source_name
from app.services.user_context import ensure_default_users, get_active_user, list_users
from app.i18n import T
from app.web.routes import register_routes


BASE_DIR = os.path.dirname(os.path.abspath(__file__))
TEMPLATES_DIR = os.path.join(BASE_DIR, "web", "templates")
STATIC_DIR = os.path.join(BASE_DIR, "web", "static")
CSRF_FIELD_NAME = "_csrf_token"
CSRF_HEADER_NAME = "X-CSRF-Token"
CSRF_SESSION_KEY = "_csrf_token"


def t(key: str, **kwargs) -> str:
    text = T.get(key, key)
    if kwargs:
        try:
            return text.format(**kwargs)
        except Exception:
            return text
    return text


def _is_same_origin_url(raw_url: str) -> bool:
    try:
        parsed = urlparse(raw_url)
    except Exception:
        return False
    if (parsed.scheme or "").lower() not in {"http", "https"}:
        return False
    return (parsed.netloc or "").lower() == (request.host or "").lower()


def _csrf_protection_enabled(app: Flask) -> bool:
    configured = app.config.get("JOBHUNT_CSRF_ENABLED")
    if configured is not None:
        return bool(configured)
    return str(app.config.get("JOBHUNT_SECURITY_MODE") or "").strip().lower() in {"protected", "production", "online"}


def _ensure_csrf_token() -> str:
    token = str(session.get(CSRF_SESSION_KEY) or "").strip()
    if not token:
        token = secrets.token_urlsafe(32)
        session[CSRF_SESSION_KEY] = token
    return token


def _request_csrf_token() -> str:
    header_token = str(request.headers.get(CSRF_HEADER_NAME) or "").strip()
    if header_token:
        return header_token
    form_token = str(request.form.get(CSRF_FIELD_NAME) or "").strip()
    if form_token:
        return form_token
    if request.is_json:
        payload = request.get_json(silent=True)
        if isinstance(payload, dict):
            return str(payload.get(CSRF_FIELD_NAME) or "").strip()
    return ""


def _basic_auth_required(app: Flask) -> bool:
    return bool(app.config.get("JOBHUNT_BASIC_AUTH_USERNAME") and app.config.get("JOBHUNT_BASIC_AUTH_PASSWORD"))


def _basic_auth_response() -> Response:
    return Response(
        "Authentication required",
        401,
        {"WWW-Authenticate": 'Basic realm="JobHunt", charset="UTF-8"'},
    )


def _basic_auth_valid(app: Flask) -> bool:
    auth = request.authorization
    if not auth:
        return False
    expected_user = str(app.config.get("JOBHUNT_BASIC_AUTH_USERNAME") or "")
    expected_password = str(app.config.get("JOBHUNT_BASIC_AUTH_PASSWORD") or "")
    return secrets.compare_digest(str(auth.username or ""), expected_user) and secrets.compare_digest(
        str(auth.password or ""),
        expected_password,
    )


def bootstrap_runtime_state() -> None:
    """
    Explicit runtime bootstrap for database schema and dynamic filter defaults.
    Keep external infra startup (e.g. Docker) in scripts/CLI, not in app factory.
    """
    init_db()
    bootstrap_db = SessionLocal()
    try:
        apply_runtime_filter_terms(bootstrap_db)
        ensure_default_users(bootstrap_db)
    finally:
        bootstrap_db.close()


def create_app() -> Flask:
    configure_logging()
    app = Flask(__name__, template_folder=TEMPLATES_DIR, static_folder=STATIC_DIR)
    app.secret_key = settings.flask_secret_key
    app.config.update(
        JOBHUNT_SECURITY_MODE=settings.security_mode,
        JOBHUNT_CSRF_ENABLED=(settings.csrf_enabled or settings.security_mode in {"protected", "production", "online"}),
        JOBHUNT_BASIC_AUTH_USERNAME=settings.basic_auth_username,
        JOBHUNT_BASIC_AUTH_PASSWORD=settings.basic_auth_password,
        MAX_CONTENT_LENGTH=settings.max_content_length,
        MAX_FORM_MEMORY_SIZE=settings.max_form_memory_size,
        MAX_FORM_PARTS=settings.max_form_parts,
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=settings.session_cookie_secure,
    )

    app.jinja_env.globals["t"] = t
    app.jinja_env.globals["source_name"] = source_name

    def asset_url(filename: str) -> str:
        clean = (filename or "").strip().lstrip("/\\")
        static_file = Path(STATIC_DIR) / clean
        version = "0"
        try:
            stat = static_file.stat()
            # Use nanosecond precision to avoid same-second cache collisions.
            mtime_ns = int(getattr(stat, "st_mtime_ns", int(stat.st_mtime * 1_000_000_000)))
            size = int(getattr(stat, "st_size", 0))
            version = f"{mtime_ns}-{size}"
        except Exception:
            version = "0"
        return url_for("static", filename=clean, v=version)

    app.jinja_env.globals["asset_url"] = asset_url

    def asset_file_uri(filename: str) -> str:
        clean = (filename or "").strip().lstrip("/\\")
        static_file = Path(STATIC_DIR) / clean
        try:
            return static_file.resolve().as_uri()
        except Exception:
            return ""

    app.jinja_env.globals["asset_file_uri"] = asset_file_uri

    app.jinja_env.globals["csrf_token"] = _ensure_csrf_token
    app.jinja_env.globals["csrf_field_name"] = CSRF_FIELD_NAME
    app.jinja_env.globals["csrf_header_name"] = CSRF_HEADER_NAME

    @app.context_processor
    def _inject_security_context():
        return {
            "csrf_protection_enabled": _csrf_protection_enabled(app),
            "csrf_field_name": CSRF_FIELD_NAME,
            "csrf_header_name": CSRF_HEADER_NAME,
            "csrf_token": _ensure_csrf_token,
        }

    @app.context_processor
    def _inject_active_user_context():
        db = SessionLocal()
        try:
            users = list_users(db)
            active = get_active_user(db)
            return {
                "active_user": active,
                "available_users": users,
            }
        except Exception:
            return {
                "active_user": None,
                "available_users": [],
            }
        finally:
            db.close()

    @app.after_request
    def _force_utf8(response):
        if response.mimetype == "text/html":
            response.headers["Content-Type"] = "text/html; charset=utf-8"
        if request.path.startswith("/static/"):
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        response.headers.setdefault("Content-Security-Policy", "frame-ancestors 'self'")
        return response

    @app.before_request
    def _guard_state_changing_requests():
        if _basic_auth_required(app) and not request.path.startswith("/static/"):
            if not _basic_auth_valid(app):
                return _basic_auth_response()
            g.basic_auth_user = request.authorization.username if request.authorization else ""
        if request.method not in {"POST", "PUT", "PATCH", "DELETE"}:
            return None
        fetch_site = (request.headers.get("Sec-Fetch-Site") or "").strip().lower()
        if fetch_site == "cross-site":
            abort(403)
        origin = (request.headers.get("Origin") or "").strip()
        if origin and not _is_same_origin_url(origin):
            abort(403)
        if _csrf_protection_enabled(app):
            expected = str(session.get(CSRF_SESSION_KEY) or "").strip()
            submitted = _request_csrf_token()
            if not expected or not submitted or not secrets.compare_digest(expected, submitted):
                abort(403)
        return None

    @app.get("/favicon.ico")
    def favicon():
        icon_file = Path(STATIC_DIR) / "favicon.ico"
        if icon_file.exists():
            return send_from_directory(
                STATIC_DIR,
                "favicon.ico",
                mimetype="image/x-icon",
                max_age=31536000,
            )
        return Response(status=204)

    @app.get("/")
    def root():
        return redirect(url_for("jobs_list"))

    @app.errorhandler(404)
    def not_found(_error):
        return (
            render_template(
                "404.html",
            ),
            404,
        )

    register_routes(app)
    return app


bootstrap_runtime_state()
app = create_app()


if __name__ == "__main__":
    app.run(host=settings.host, port=settings.port, debug=settings.debug)

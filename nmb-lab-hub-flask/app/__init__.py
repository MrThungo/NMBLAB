"""Application factory."""
import os
from datetime import datetime, timedelta
from flask import Flask, redirect, url_for, request, jsonify, flash
from flask_login import LoginManager, current_user, logout_user
from flask_migrate import Migrate
from flask_mail import Mail
from itsdangerous import URLSafeTimedSerializer
from sqlalchemy import inspect, text

from .extensions import db
from .models import User
from .DefaultUsers import create_default_users

login_manager = LoginManager()
login_manager.login_view = "auth.login"
login_manager.session_protection = "basic"
migrate = Migrate()
mail = Mail()


@login_manager.user_loader
def load_user(user_id):
    return db.session.get(User, user_id)


def _ensure_columns(app):
    """Lightweight ALTER TABLE for SQLite when adding new columns to existing DBs."""
    with app.app_context():
        insp = inspect(db.engine)
        if "users" in insp.get_table_names():
            cols = {c["name"] for c in insp.get_columns("users")}
            for ddl in [
                ("is_blocked",     "ALTER TABLE users ADD COLUMN is_blocked BOOLEAN NOT NULL DEFAULT 0"),
                ("last_seen",      "ALTER TABLE users ADD COLUMN last_seen DATETIME"),
                ("is_deactivated", "ALTER TABLE users ADD COLUMN is_deactivated BOOLEAN NOT NULL DEFAULT 0"),
                ("deactivated_at", "ALTER TABLE users ADD COLUMN deactivated_at DATETIME"),
            ]:
                if ddl[0] not in cols:
                    db.session.execute(text(ddl[1]))
                    db.session.commit()


def _env_bool(name, default=False):
    v = os.environ.get(name)
    if v is None:
        return default
    return v.strip().lower() in ("1", "true", "yes", "on")


def create_app():
    app = Flask(__name__, static_folder="static", template_folder="templates")
    app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY", "6357816b669fabdc4cbc")
    app.config["SQLALCHEMY_DATABASE_URI"] = os.environ.get("DATABASE_URL", "sqlite:///nmb.db")
    app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False

    # Sessions
    app.config["PERMANENT_SESSION_LIFETIME"] = timedelta(hours=12)
    app.config["SESSION_COOKIE_HTTPONLY"] = True
    app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
    app.config["REMEMBER_COOKIE_DURATION"] = timedelta(days=30)
    app.config["REMEMBER_COOKIE_HTTPONLY"] = True
    app.config["REMEMBER_COOKIE_SAMESITE"] = "Lax"

    # SMTP / Flask-Mail (set via env: MAIL_SERVER, MAIL_PORT, MAIL_USERNAME, MAIL_PASSWORD,
    # MAIL_USE_TLS, MAIL_USE_SSL, MAIL_DEFAULT_SENDER, APP_BASE_URL)
    app.config["MAIL_SERVER"]   = os.environ.get("MAIL_SERVER", "localhost")
    app.config["MAIL_PORT"]     = int(os.environ.get("MAIL_PORT", "587"))
    app.config["MAIL_USERNAME"] = os.environ.get("MAIL_USERNAME") or None
    app.config["MAIL_PASSWORD"] = os.environ.get("MAIL_PASSWORD") or None
    app.config["MAIL_USE_TLS"]  = _env_bool("MAIL_USE_TLS", True)
    app.config["MAIL_USE_SSL"]  = _env_bool("MAIL_USE_SSL", False)
    app.config["MAIL_DEFAULT_SENDER"] = os.environ.get(
        "MAIL_DEFAULT_SENDER", "no-reply@nmbhlab.local"
    )
    app.config["APP_BASE_URL"] = os.environ.get("APP_BASE_URL", "")
    # Password-reset token lifetime: 5 minutes
    app.config["PASSWORD_RESET_MAX_AGE_SECONDS"] = 300

    # Avatar uploads
    app.config["AVATAR_UPLOAD_DIR"] = os.path.join(app.static_folder, "avatars")
    os.makedirs(app.config["AVATAR_UPLOAD_DIR"], exist_ok=True)
    os.makedirs(app.instance_path, exist_ok=True)

    db.init_app(app)
    login_manager.init_app(app)
    migrate.init_app(app, db)
    mail.init_app(app)

    # Token serializer for password-reset links
    app.password_reset_serializer = URLSafeTimedSerializer(
        app.config["SECRET_KEY"], salt="password-reset"
    )

    from .blueprints.public import bp as public_bp
    from .blueprints.auth import bp as auth_bp
    from .blueprints.doctor import bp as doctor_bp
    from .blueprints.patient import bp as patient_bp
    from .blueprints.technician import bp as technician_bp
    from .blueprints.manager import bp as manager_bp
    from .blueprints.admin import bp as admin_bp
    from .blueprints.api import bp as api_bp

    app.register_blueprint(public_bp)
    app.register_blueprint(auth_bp, url_prefix="/auth")
    app.register_blueprint(doctor_bp, url_prefix="/doctor")
    app.register_blueprint(patient_bp, url_prefix="/patient")
    app.register_blueprint(technician_bp, url_prefix="/technician")
    app.register_blueprint(manager_bp, url_prefix="/manager")
    app.register_blueprint(admin_bp, url_prefix="/admin")
    app.register_blueprint(api_bp, url_prefix="/api")

    from .avatar_utils import render_avatar, initials_for
    from .DefaultUsers import DEFAULT_USER_EMAILS
    app.jinja_env.globals["render_avatar"] = render_avatar
    app.jinja_env.globals["initials_for"] = initials_for
    app.jinja_env.globals["DEFAULT_USER_EMAILS"] = DEFAULT_USER_EMAILS

    @app.before_request
    def _global_guard():
        if current_user.is_authenticated and (
            getattr(current_user, "is_blocked", False)
            or getattr(current_user, "is_deactivated", False)
        ):
            reason = "blocked" if getattr(current_user, "is_blocked", False) else "deactivated"
            msg = ("Your account has been blocked. Please contact an administrator."
                   if reason == "blocked"
                   else "Your account is deactivated. An administrator must reactivate it before you can sign in.")
            logout_user()
            if request.path.startswith("/api/"):
                return jsonify({"error": reason, "message": msg}), 401
            if request.endpoint not in ("auth.login", "public.landing", "static"):
                flash(msg, "error")
                return redirect(url_for("auth.login"))
        if current_user.is_authenticated:
            try:
                current_user.last_seen = datetime.now()
                db.session.commit()
            except Exception:
                db.session.rollback()

    @app.route("/app")
    def app_home():
        if not current_user.is_authenticated:
            return redirect(url_for("auth.login"))
        if current_user.is_pending:
            return redirect(url_for("auth.pending"))
        return redirect(url_for(_home_endpoint_for(current_user)))

    @app.errorhandler(404)
    def not_found(_):
        from flask import render_template
        return render_template("404.html"), 404

    with app.app_context():
        db.create_all()
        _ensure_columns(app)
        create_default_users()
    return app


def _home_endpoint_for(user):
    return {
        "admin": "admin.dashboard",
        "lab_manager": "manager.dashboard",
        "doctor": "doctor.dashboard",
        "lab_technician": "technician.dashboard",
        "patient": "patient.dashboard",
    }.get(user.primary_role, "auth.login")

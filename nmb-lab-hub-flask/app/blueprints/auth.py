import secrets
from flask import (
    Blueprint, render_template, redirect, url_for, flash, request, current_app
)
from flask_login import login_user, logout_user, login_required, current_user
from flask_mail import Message
from itsdangerous import BadSignature, SignatureExpired

from ..extensions import db
from ..models import User, UserRole, Patient
from ..services import notify_admins, log_audit

bp = Blueprint("auth", __name__, template_folder="../templates/auth")


def _post_login_redirect(user):
    if user.is_pending:
        if user.must_change_password:
            return redirect(url_for("auth.change_password"))
        return redirect(url_for("auth.pending"))
    return redirect(url_for("app_home"))


@bp.route("/login", methods=["GET", "POST"])
def login():
    if current_user.is_authenticated:
        return _post_login_redirect(current_user)
    if request.method == "POST":
        email = (request.form.get("email") or "").lower().strip()
        password = request.form.get("password") or ""
        remember = request.form.get("remember") in ("on", "1", "true", "yes")
        if not email or not password:
            flash("Email and password are required.", "error")
        else:
            user = User.query.filter_by(email=email).first()
            if user and getattr(user, "is_blocked", False):
                flash("Your account has been blocked. Please contact an administrator.", "error")
            elif user and getattr(user, "is_deactivated", False):
                flash("Your account is deactivated. An administrator must reactivate it before you can sign in.", "error")
            elif user and user.check_password(password):
                login_user(user, remember=remember)
                from flask import session
                session.permanent = remember
                if user.must_change_password:
                    session["_temp_password"] = password
                return _post_login_redirect(user)
            else:
                flash("Invalid email or password", "error")
    return render_template("auth/login.html")


@bp.route("/signup", methods=["GET", "POST"])
def signup():
    """Public self-registration. New accounts default to the Patient role."""
    if current_user.is_authenticated:
        return _post_login_redirect(current_user)
    if request.method == "POST":
        full_name = (request.form.get("full_name") or "").strip()
        email = (request.form.get("email") or "").lower().strip()
        if not full_name or not email:
            flash("Full name and email are required.", "error")
        elif User.query.filter_by(email=email).first():
            flash("That email is already registered.", "error")
        else:
            generated_password = secrets.token_urlsafe(9)
            user = User(email=email, full_name=full_name, must_change_password=True)
            user.set_password(generated_password)
            db.session.add(user)
            db.session.flush()
            db.session.add(UserRole(user_id=user.id, role="patient"))
            db.session.add(Patient(
                profile_id=user.id, mrn="MRN-" + user.id[:8],
                full_name=user.full_name, email=user.email,
            ))
            notify_admins(
                "New patient registered",
                f"{user.full_name} ({user.email}) just signed up as a patient.",
                url_for("admin.users"),
            )
            log_audit(user.id, "signup", "user", user.id)
            db.session.commit()
            login_user(user)
            flash(
                f"Welcome! Your temporary password is: {generated_password} — "
                "you must change it now.",
                "success",
            )
            return redirect(url_for("app_home"))
    return render_template("auth/signup.html")


@bp.route("/pending")
@login_required
def pending():
    if not current_user.is_pending:
        return redirect(url_for("app_home"))
    return render_template("auth/pending.html")


@bp.route("/change-password", methods=["GET", "POST"])
@login_required
def change_password():
    from flask import session
    temp_password = session.get("_temp_password", "")
    if request.method == "POST":
        current = request.form.get("current_password") or ""
        new = request.form.get("new_password") or ""
        confirm = request.form.get("confirm_password") or ""
        if not current_user.check_password(current):
            flash("Current password is incorrect.", "error")
        elif len(new) < 8:
            flash("New password must be at least 8 characters.", "error")
        elif new != confirm:
            flash("New passwords do not match.", "error")
        else:
            current_user.set_password(new)
            current_user.must_change_password = False
            db.session.commit()
            session.pop("_temp_password", None)
            flash("Password updated.", "success")
            return redirect(url_for("app_home"))
    return render_template(
        "auth/change_password.html",
        temp_password=temp_password,
        first_login=current_user.must_change_password,
    )


@bp.route("/logout")
@login_required
def logout():
    logout_user()
    return redirect(url_for("public.landing"))


# ---------------------------------------------------------------------------
# Forgot password (sends a 5-minute reset link via SMTP)
# ---------------------------------------------------------------------------

def _build_reset_url(token: str) -> str:
    base = current_app.config.get("APP_BASE_URL") or request.host_url.rstrip("/")
    return f"{base}{url_for('auth.reset_password', token=token)}"


def _send_reset_email(user: User, reset_url: str) -> bool:
    from .. import mail
    try:
        msg = Message(
            subject="NMB-HLab — password reset",
            recipients=[user.email],
            body=(
                f"Hello {user.full_name or user.email},\n\n"
                "We received a request to reset the password on your NMB-HLab account.\n"
                f"Use the secure link below to set a new password. It will expire in 5 minutes.\n\n"
                f"{reset_url}\n\n"
                "If you did not request this, you can ignore this email — your "
                "password will not be changed.\n\n"
                "— NMB-HLab"
            ),
        )
        mail.send(msg)
        return True
    except Exception as exc:  # SMTP not configured / unreachable
        current_app.logger.warning("Password-reset email failed: %s", exc)
        current_app.logger.warning("Reset link (dev fallback): %s", reset_url)
        return False


@bp.route("/forgot-password", methods=["GET", "POST"])
def forgot_password():
    if current_user.is_authenticated:
        return _post_login_redirect(current_user)
    if request.method == "POST":
        email = (request.form.get("email") or "").lower().strip()
        if not email:
            flash("Please enter your email address.", "error")
            return render_template("auth/forgot_password.html")
        user = User.query.filter_by(email=email).first()
        # Always respond the same way to avoid leaking which emails exist.
        if user:
            token = current_app.password_reset_serializer.dumps(user.id)
            reset_url = _build_reset_url(token)
            sent = _send_reset_email(user, reset_url)
            log_audit(user.id, "request_password_reset", "user", user.id)
            db.session.commit()
            if not sent:
                # Surface link in dev if SMTP isn't configured.
                flash(
                    "Email could not be sent (SMTP not configured). Reset link "
                    f"(valid 5 minutes): {reset_url}",
                    "error",
                )
                return render_template("auth/forgot_password.html")
        flash(
            "If that email matches an account, we've sent a password reset "
            "link. The link will expire in 5 minutes.",
            "success",
        )
        return redirect(url_for("auth.login"))
    return render_template("auth/forgot_password.html")


@bp.route("/reset-password/<token>", methods=["GET", "POST"])
def reset_password(token):
    max_age = current_app.config["PASSWORD_RESET_MAX_AGE_SECONDS"]
    try:
        user_id = current_app.password_reset_serializer.loads(token, max_age=max_age)
    except SignatureExpired:
        flash("This reset link has expired. Please request a new one.", "error")
        return redirect(url_for("auth.forgot_password"))
    except BadSignature:
        flash("This reset link is invalid.", "error")
        return redirect(url_for("auth.forgot_password"))

    user = db.session.get(User, user_id)
    if not user:
        flash("Account no longer exists.", "error")
        return redirect(url_for("auth.forgot_password"))

    if request.method == "POST":
        new = request.form.get("new_password") or ""
        confirm = request.form.get("confirm_password") or ""
        if len(new) < 8:
            flash("Password must be at least 8 characters.", "error")
        elif new != confirm:
            flash("Passwords do not match.", "error")
        else:
            user.set_password(new)
            user.must_change_password = False
            log_audit(user.id, "complete_password_reset", "user", user.id)
            db.session.commit()
            flash("Password updated. You can now sign in.", "success")
            return redirect(url_for("auth.login"))
    return render_template("auth/reset_password.html", email=user.email)

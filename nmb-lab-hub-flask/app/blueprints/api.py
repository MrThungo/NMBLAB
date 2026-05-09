"""Tiny JSON API consumed by the frontend (notification bell, blocked-user heartbeat, online users)."""
from datetime import datetime, timedelta
from flask import Blueprint, jsonify, request
from flask_login import login_required, current_user
from ..extensions import db
from ..models import Notification, User, UserRole

bp = Blueprint("api", __name__)

ONLINE_WINDOW_SECONDS = 120  # users with last_seen within 2 minutes count as online


@bp.route("/me")
def me():
    """Lightweight heartbeat used by the client to detect blocked/expired sessions."""
    if not current_user.is_authenticated:
        return jsonify({"authenticated": False, "blocked": False})
    return jsonify({
        "authenticated": True,
        "blocked": bool(getattr(current_user, "is_blocked", False)),
        "id": current_user.id,
        "email": current_user.email,
        "role": current_user.primary_role,
    })


@bp.route("/notifications")
@login_required
def list_notifications():
    rows = (Notification.query
            .filter_by(user_id=current_user.id)
            .order_by(Notification.created_at.desc())
            .limit(20).all())
    return jsonify([
        {"id": n.id, "title": n.title, "body": n.body, "link": n.link,
         "read": n.read, "created_at": n.created_at.isoformat()}
        for n in rows
    ])


@bp.route("/notifications/<nid>/read", methods=["POST"])
@login_required
def mark_read(nid):
    n = db.session.get(Notification, nid)
    if not n or n.user_id != current_user.id:
        return jsonify({"error": "not found"}), 404
    n.read = True
    db.session.commit()
    return jsonify({"ok": True})


@bp.route("/online-users")
@login_required
def online_users():
    """Super-admin only feed of currently online users."""
    if not (current_user.has_role("super_admin")):
        return jsonify({"error": "forbidden"}), 403
    cutoff = datetime.utcnow() - timedelta(seconds=ONLINE_WINDOW_SECONDS)
    rows = (User.query
            .filter(User.last_seen != None)  # noqa: E711
            .filter(User.last_seen >= cutoff)
            .order_by(User.last_seen.desc()).all())
    return jsonify({
        "count": len(rows),
        "users": [
            {"id": u.id, "email": u.email, "full_name": u.full_name,
             "role": u.primary_role, "avatar_url": u.avatar_url,
             "last_seen": u.last_seen.isoformat() if u.last_seen else None}
            for u in rows
        ],
    })

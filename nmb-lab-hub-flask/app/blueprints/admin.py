"""Admin: full management of every table + block/unblock + password reveal."""
import secrets
from datetime import datetime, timedelta
from flask import Blueprint, render_template, redirect, url_for, request, flash, abort, jsonify
from flask_login import login_required, current_user
from sqlalchemy import func

from ..extensions import db
from ..auth_utils import role_required
from ..models import (
    User, UserRole, AuditLog, Patient, TestCatalog, TestRequest, TestRequestItem,
    Supplier, Consumable, StockMovement, Notification,
    ROLES, ROLE_LABELS, REQUEST_STATUSES,
)
from ..services import notify, log_audit

bp = Blueprint("admin", __name__, template_folder="../templates/admin")


@bp.before_request
@login_required
@role_required("admin")
def _gate():
    pass


@bp.route("/online-users")
def online_users():
    """Paginated grid of currently online users (active in the last 2 minutes)."""
    from datetime import datetime, timedelta
    page = max(1, int(request.args.get("page", 1)))
    per_page = 12
    cutoff = datetime.utcnow() - timedelta(seconds=120)
    q = (User.query
         .filter(User.last_seen != None)  # noqa: E711
         .filter(User.last_seen >= cutoff)
         .order_by(User.last_seen.desc()))
    total = q.count()
    users_page = q.offset((page - 1) * per_page).limit(per_page).all()
    pages = max(1, (total + per_page - 1) // per_page)
    return render_template(
        "admin/online_users.html",
        users=users_page, page=page, pages=pages, total=total,
        ROLE_LABELS=ROLE_LABELS,
    )


# ---------- Dashboard with charts ----------
@bp.route("/")
def dashboard():
    users = User.query.all()
    pending_count = sum(1 for u in users if u.is_pending)
    blocked_count = sum(1 for u in users if getattr(u, "is_blocked", False))

    # Users by role (for pie chart)
    role_counts = {ROLE_LABELS[r]: 0 for r in ROLES}
    role_counts["Pending"] = 0
    for u in users:
        if u.is_pending:
            role_counts["Pending"] += 1
        else:
            role_counts[ROLE_LABELS[u.primary_role]] += 1

    # Requests by status (bar chart)
    status_rows = (db.session.query(TestRequest.status, func.count(TestRequest.id))
                   .group_by(TestRequest.status).all())
    status_counts = {s: 0 for s in REQUEST_STATUSES}
    for s, n in status_rows:
        status_counts[s] = n

    # Requests over the last 14 days (line chart)
    today = datetime.utcnow().date()
    days = [(today - timedelta(days=i)) for i in range(13, -1, -1)]
    by_day = {d.isoformat(): 0 for d in days}
    cutoff = datetime.combine(days[0], datetime.min.time())
    rows = (db.session.query(func.date(TestRequest.created_at), func.count(TestRequest.id))
            .filter(TestRequest.created_at >= cutoff)
            .group_by(func.date(TestRequest.created_at)).all())
    for d, n in rows:
        key = d if isinstance(d, str) else d.isoformat()
        if key in by_day:
            by_day[key] = n

    return render_template(
        "admin/dashboard.html",
        user_count=len(users),
        pending_count=pending_count,
        blocked_count=blocked_count,
        request_count=TestRequest.query.count(),
        patient_count=Patient.query.count(),
        logs=AuditLog.query.order_by(AuditLog.created_at.desc()).limit(15).all(),
        chart_roles_labels=list(role_counts.keys()),
        chart_roles_values=list(role_counts.values()),
        chart_status_labels=list(status_counts.keys()),
        chart_status_values=list(status_counts.values()),
        chart_days_labels=list(by_day.keys()),
        chart_days_values=list(by_day.values()),
    )


# ---------- Users & roles ----------
@bp.route("/users")
def users():
    rows = User.query.order_by(User.created_at.desc()).all()
    return render_template("admin/users.html", users=rows, ROLES=ROLES, ROLE_LABELS=ROLE_LABELS)


@bp.route("/users/<user_id>")
def user_detail(user_id):
    u = db.session.get(User, user_id)
    if not u:
        abort(404)
    return render_template("admin/user_detail.html", u=u, ROLES=ROLES, ROLE_LABELS=ROLE_LABELS)


@bp.route("/users/<user_id>/role", methods=["POST"])
def set_role(user_id):
    u = db.session.get(User, user_id)
    if not u:
        abort(404)
    new_role = request.form.get("role", "").strip()
    if new_role not in ROLES:
        flash("Invalid role.", "error")
        return redirect(url_for("admin.users"))
    UserRole.query.filter_by(user_id=u.id).delete()
    db.session.add(UserRole(user_id=u.id, role=new_role))
    if new_role == "patient" and not u.patient_record:
        db.session.add(Patient(
            profile_id=u.id, mrn="MRN-" + u.id[:8],
            full_name=u.full_name or u.email, email=u.email,
        ))
    notify(u.id, "Your access has been granted",
           f"You are now a {ROLE_LABELS[new_role]}. Sign in to access your dashboard.", "/app")
    log_audit(current_user.id, "assign_role", "user", u.id, {"role": new_role})
    db.session.commit()
    flash(f"{u.email} is now {ROLE_LABELS[new_role]}.", "success")
    return redirect(request.referrer or url_for("admin.users"))


@bp.route("/users/<user_id>/revoke", methods=["POST"])
def revoke(user_id):
    u = db.session.get(User, user_id)
    if not u:
        abort(404)
    UserRole.query.filter_by(user_id=u.id).delete()
    log_audit(current_user.id, "revoke_roles", "user", u.id)
    db.session.commit()
    flash(f"Roles revoked for {u.email}.", "success")
    return redirect(request.referrer or url_for("admin.users"))


@bp.route("/users/<user_id>/block", methods=["POST"])
def block(user_id):
    u = db.session.get(User, user_id)
    if not u:
        abort(404)
    if u.id == current_user.id:
        flash("You cannot block your own account.", "error")
        return redirect(request.referrer or url_for("admin.users"))
    u.is_blocked = True
    log_audit(current_user.id, "block_user", "user", u.id)
    db.session.commit()
    flash(f"{u.email} has been blocked.", "success")
    return redirect(request.referrer or url_for("admin.users"))


@bp.route("/users/<user_id>/unblock", methods=["POST"])
def unblock(user_id):
    u = db.session.get(User, user_id)
    if not u:
        abort(404)
    u.is_blocked = False
    log_audit(current_user.id, "unblock_user", "user", u.id)
    db.session.commit()
    flash(f"{u.email} has been unblocked.", "success")
    return redirect(request.referrer or url_for("admin.users"))


@bp.route("/users/<user_id>/activate", methods=["POST"])
def activate(user_id):
    """Reactivate a soft-deleted (self-deactivated) account."""
    u = db.session.get(User, user_id)
    if not u:
        abort(404)
    u.is_deactivated = False
    u.deactivated_at = None
    log_audit(current_user.id, "activate_user", "user", u.id)
    db.session.commit()
    flash(f"{u.email} has been reactivated.", "success")
    return redirect(request.referrer or url_for("admin.users"))


@bp.route("/users/<user_id>/reset-password", methods=["POST"])
def reset_password(user_id):
    u = db.session.get(User, user_id)
    if not u:
        abort(404)
    new_pw = secrets.token_urlsafe(9)
    u.set_password(new_pw)
    u.must_change_password = True
    log_audit(current_user.id, "reset_password", "user", u.id)
    db.session.commit()
    flash(f"Temporary password for {u.email}: {new_pw} (share securely).", "success")
    return redirect(request.referrer or url_for("admin.user_detail", user_id=u.id))


@bp.route("/users/<user_id>/delete", methods=["POST"])
def delete_user(user_id):
    u = db.session.get(User, user_id)
    if not u:
        abort(404)
    if u.id == current_user.id:
        flash("You cannot delete your own account.", "error")
        return redirect(url_for("admin.users"))
    email = u.email
    db.session.delete(u)
    log_audit(current_user.id, "delete_user", "user", user_id)
    db.session.commit()
    flash(f"{email} deleted.", "success")
    return redirect(url_for("admin.users"))


# ---------- Generic admin tables ----------
@bp.route("/patients")
def patients():
    rows = Patient.query.order_by(Patient.created_at.desc()).all()
    return render_template("admin/patients.html", rows=rows)


@bp.route("/tests")
def tests():
    rows = TestCatalog.query.order_by(TestCatalog.code).all()
    return render_template("admin/tests.html", rows=rows)


@bp.route("/tests/new", methods=["POST"])
def tests_new():
    code = (request.form.get("code") or "").strip().upper()
    name = (request.form.get("name") or "").strip()
    cat = (request.form.get("category") or "General").strip()
    units = request.form.get("units") or None
    tat = int(request.form.get("turnaround_hours") or 24)
    if not code or not name:
        flash("Code and name required.", "error")
    elif TestCatalog.query.filter_by(code=code).first():
        flash("Code already exists.", "error")
    else:
        db.session.add(TestCatalog(code=code, name=name, category=cat,
                                   units=units, turnaround_hours=tat, active=True))
        log_audit(current_user.id, "create_test", "test_catalog", code)
        db.session.commit()
        flash("Test added.", "success")
    return redirect(url_for("admin.tests"))


@bp.route("/tests/<tid>/toggle", methods=["POST"])
def tests_toggle(tid):
    t = db.session.get(TestCatalog, tid)
    if not t: abort(404)
    t.active = not t.active
    db.session.commit()
    return redirect(url_for("admin.tests"))


@bp.route("/tests/<tid>/delete", methods=["POST"])
def tests_delete(tid):
    t = db.session.get(TestCatalog, tid)
    if not t: abort(404)
    db.session.delete(t)
    db.session.commit()
    flash("Test removed.", "success")
    return redirect(url_for("admin.tests"))


@bp.route("/requests")
def requests_list():
    rows = TestRequest.query.order_by(TestRequest.created_at.desc()).limit(200).all()
    return render_template("admin/requests.html", rows=rows)


@bp.route("/suppliers")
def suppliers():
    rows = Supplier.query.order_by(Supplier.name).all()
    return render_template("admin/suppliers.html", rows=rows)


@bp.route("/suppliers/new", methods=["POST"])
def suppliers_new():
    name = (request.form.get("name") or "").strip()
    if not name:
        flash("Name required.", "error")
    else:
        db.session.add(Supplier(
            name=name,
            contact_name=request.form.get("contact_name") or None,
            email=request.form.get("email") or None,
            phone=request.form.get("phone") or None,
        ))
        db.session.commit()
        flash("Supplier added.", "success")
    return redirect(url_for("admin.suppliers"))


@bp.route("/suppliers/<sid>/delete", methods=["POST"])
def suppliers_delete(sid):
    s = db.session.get(Supplier, sid)
    if not s: abort(404)
    db.session.delete(s); db.session.commit()
    return redirect(url_for("admin.suppliers"))


@bp.route("/consumables")
def consumables():
    rows = Consumable.query.order_by(Consumable.name).all()
    return render_template("admin/consumables.html", rows=rows, suppliers=Supplier.query.all())


@bp.route("/consumables/new", methods=["POST"])
def consumables_new():
    sku = (request.form.get("sku") or "").strip().upper()
    name = (request.form.get("name") or "").strip()
    if not sku or not name:
        flash("SKU and name required.", "error")
    elif Consumable.query.filter_by(sku=sku).first():
        flash("SKU already exists.", "error")
    else:
        db.session.add(Consumable(
            sku=sku, name=name,
            category=request.form.get("category") or "General",
            unit=request.form.get("unit") or "unit",
            current_stock=int(request.form.get("current_stock") or 0),
            reorder_level=int(request.form.get("reorder_level") or 10),
            supplier_id=request.form.get("supplier_id") or None,
        ))
        db.session.commit()
        flash("Consumable added.", "success")
    return redirect(url_for("admin.consumables"))


@bp.route("/consumables/<cid>/delete", methods=["POST"])
def consumables_delete(cid):
    c = db.session.get(Consumable, cid)
    if not c: abort(404)
    db.session.delete(c); db.session.commit()
    return redirect(url_for("admin.consumables"))


@bp.route("/audit")
def audit():
    rows = AuditLog.query.order_by(AuditLog.created_at.desc()).limit(500).all()
    return render_template("admin/audit.html", rows=rows)


@bp.route("/notifications")
def notifications():
    rows = Notification.query.order_by(Notification.created_at.desc()).limit(200).all()
    return render_template("admin/notifications.html", rows=rows)


# ---------- Admin reports ----------
@bp.route("/reports")
def reports():
    from flask import send_file
    from ..reports import build_report_pdf, parse_range
    frm, to, start, end = parse_range(request.args)

    user_rows = (db.session.query(UserRole.role, func.count(UserRole.id))
                 .group_by(UserRole.role).all())
    req_rows = (db.session.query(TestRequest.status, func.count(TestRequest.id))
                .filter(TestRequest.created_at.between(start, end))
                .group_by(TestRequest.status).all())
    by_doctor = (db.session.query(User.full_name, func.count(TestRequest.id))
                 .join(TestRequest, TestRequest.doctor_id == User.id)
                 .filter(TestRequest.created_at.between(start, end))
                 .group_by(User.full_name)
                 .order_by(func.count(TestRequest.id).desc()).limit(10).all())
    audit_count = (AuditLog.query
                   .filter(AuditLog.created_at.between(start, end)).count())

    if request.args.get("format") == "pdf":
        sections = [
            {"heading": "Users by role",
             "headers": ["Role", "Count"],
             "rows": [[ROLE_LABELS.get(r, r), n] for r, n in user_rows] or [["No users", 0]]},
            {"heading": "Requests by status (in range)",
             "headers": ["Status", "Count"],
             "rows": [[s, n] for s, n in req_rows] or [["No requests", 0]]},
            {"heading": "Top doctors by requests (in range)",
             "headers": ["Doctor", "Requests"],
             "rows": [[(name or "—"), n] for name, n in by_doctor] or [["No data", 0]]},
        ]
        buf = build_report_pdf(
            "Administrator Report",
            subtitle=f"Range: {frm:%Y-%m-%d} \u2192 {to:%Y-%m-%d}",
            summary=[f"Audit log entries in range: <b>{audit_count}</b>",
                     f"Total users: <b>{User.query.count()}</b>"],
            sections=sections,
        )
        return send_file(buf, mimetype="application/pdf", as_attachment=True,
                         download_name=f"admin-report-{frm}_{to}.pdf")
    return render_template("admin/reports.html",
                           frm=frm, to=to,
                           user_rows=user_rows, req_rows=req_rows,
                           by_doctor=by_doctor, audit_count=audit_count,
                           ROLE_LABELS=ROLE_LABELS)

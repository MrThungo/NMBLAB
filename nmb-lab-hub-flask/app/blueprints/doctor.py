import secrets
from flask import Blueprint, render_template, redirect, url_for, request, flash, abort
from flask_login import login_required, current_user

from ..extensions import db
from ..auth_utils import role_required
from ..models import (
    Patient, TestRequest, TestRequestItem, TestCatalog, PRIORITIES,
    User, UserRole, ROLE_LABELS,
)
from ..services import release_request, log_audit, notify

bp = Blueprint("doctor", __name__, template_folder="../templates/doctor")


@bp.before_request
@login_required
@role_required("doctor")
def _gate():
    pass


@bp.route("/")
def dashboard():
    my = TestRequest.query.filter_by(doctor_id=current_user.id)
    stats = {
        "open": my.filter(TestRequest.status.in_(["submitted", "samples_received", "in_progress"])).count(),
        "verified": my.filter_by(status="verified").count(),
        "released": my.filter_by(status="released").count(),
        "total": my.count(),
    }
    recent = my.order_by(TestRequest.created_at.desc()).limit(8).all()
    return render_template("doctor/dashboard.html", stats=stats, recent=recent)


@bp.route("/patients")
def patients():
    rows = Patient.query.order_by(Patient.full_name).all()
    return render_template("doctor/patients.html", patients=rows)


@bp.route("/requests")
def requests_list():
    rows = (TestRequest.query
            .filter_by(doctor_id=current_user.id)
            .order_by(TestRequest.created_at.desc()).all())
    return render_template("doctor/requests.html", requests=rows)


@bp.route("/requests/new", methods=["GET", "POST"])
def request_new():
    patients = Patient.query.order_by(Patient.full_name).all()
    tests = TestCatalog.query.filter_by(active=True).order_by(TestCatalog.code).all()
    if request.method == "POST":
        patient_id = request.form.get("patient_id") or ""
        priority = request.form.get("priority") or "routine"
        clinical_notes = request.form.get("clinical_notes") or ""
        test_ids = request.form.getlist("test_ids")
        if not patient_id or not test_ids:
            flash("Patient and at least one test are required.", "error")
        elif priority not in PRIORITIES:
            flash("Invalid priority.", "error")
        else:
            req = TestRequest(
                request_number=TestRequest.generate_number(),
                patient_id=patient_id,
                doctor_id=current_user.id,
                priority=priority,
                clinical_notes=clinical_notes,
            )
            db.session.add(req)
            db.session.flush()
            for tid in test_ids:
                db.session.add(TestRequestItem(request_id=req.id, test_id=tid))
            log_audit(current_user.id, "create_request", "test_request", req.id)
            db.session.commit()
            flash(f"Request {req.request_number} created.", "success")
            return redirect(url_for("doctor.request_detail", request_id=req.id))
    return render_template(
        "doctor/request_new.html",
        patients=patients, tests=tests, priorities=PRIORITIES,
    )


@bp.route("/requests/<request_id>")
def request_detail(request_id):
    req = db.session.get(TestRequest, request_id)
    if not req or req.doctor_id != current_user.id:
        abort(404)
    return render_template("doctor/request_detail.html", req=req)


@bp.route("/requests/<request_id>/release", methods=["POST"])
def request_release(request_id):
    req = db.session.get(TestRequest, request_id)
    if not req or req.doctor_id != current_user.id:
        abort(404)
    if req.status != "verified":
        flash("Only verified requests can be released.", "error")
        return redirect(url_for("doctor.request_detail", request_id=req.id))
    release_request(req, current_user.id)
    db.session.commit()
    flash("Results released to patient.", "success")
    return redirect(url_for("doctor.request_detail", request_id=req.id))


# ---------- Doctor adds new patients only ----------
@bp.route("/users/new", methods=["GET", "POST"])
def user_new():
    if request.method == "POST":
        full_name = (request.form.get("full_name") or "").strip()
        email = (request.form.get("email") or "").lower().strip()
        # Doctors can only create Patient accounts. Any submitted role is ignored.
        role = "patient"
        if not full_name or not email:
            flash("Full name and email are required.", "error")
        elif User.query.filter_by(email=email).first():
            flash("That email is already registered.", "error")
        else:
            generated = secrets.token_urlsafe(9)
            u = User(email=email, full_name=full_name, must_change_password=True)
            u.set_password(generated)
            db.session.add(u)
            db.session.flush()
            db.session.add(UserRole(user_id=u.id, role=role))
            db.session.add(Patient(
                profile_id=u.id, mrn="MRN-" + u.id[:8],
                full_name=full_name, email=email,
            ))
            notify(u.id, "Your NMB-Lab account is ready",
                   f"You have been added as a {ROLE_LABELS[role]}. Sign in and change your password.", "/app")
            log_audit(current_user.id, "doctor_create_patient", "user", u.id, {"role": role})
            db.session.commit()
            flash(
                f"Patient account created for {email}. "
                f"Temporary password: {generated} (share securely).",
                "success",
            )
            return redirect(url_for("doctor.user_new"))
    return render_template("doctor/user_new.html")



# ---------- Doctor reports ----------
@bp.route("/reports")
def reports():
    from flask import send_file
    from sqlalchemy import func
    from ..reports import build_report_pdf, parse_range
    from ..models import TestCatalog
    frm, to, start, end = parse_range(request.args)

    qs = TestRequest.query.filter(TestRequest.doctor_id == current_user.id,
                                  TestRequest.created_at.between(start, end))
    total = qs.count()
    by_status = (db.session.query(TestRequest.status, db.func.count(TestRequest.id))
                 .filter(TestRequest.doctor_id == current_user.id,
                         TestRequest.created_at.between(start, end))
                 .group_by(TestRequest.status).all())
    by_priority = (db.session.query(TestRequest.priority, db.func.count(TestRequest.id))
                   .filter(TestRequest.doctor_id == current_user.id,
                           TestRequest.created_at.between(start, end))
                   .group_by(TestRequest.priority).all())
    rows = qs.order_by(TestRequest.created_at.desc()).all()
    abnormal_count = sum(1 for r in rows for it in r.items if it.abnormal_flag)

    if request.args.get("format") == "pdf":
        detail = [[r.request_number,
                   r.patient.full_name if r.patient else "—",
                   r.priority, r.status,
                   r.created_at.strftime("%Y-%m-%d"),
                   len(r.items)] for r in rows] or [["No requests", "", "", "", "", ""]]
        sections = [
            {"heading": "Requests by status",
             "headers": ["Status", "Count"],
             "rows": [[s, n] for s, n in by_status] or [["No data", 0]]},
            {"heading": "Requests by priority",
             "headers": ["Priority", "Count"],
             "rows": [[p, n] for p, n in by_priority] or [["No data", 0]]},
            {"heading": "All requests in range",
             "headers": ["Request #", "Patient", "Priority", "Status", "Created", "Tests"],
             "rows": detail},
        ]
        buf = build_report_pdf(
            f"Doctor Report — {current_user.full_name or current_user.email}",
            subtitle=f"Range: {frm:%Y-%m-%d} \u2192 {to:%Y-%m-%d}",
            summary=[f"Total requests submitted: <b>{total}</b>",
                     f"Abnormal results in range: <b>{abnormal_count}</b>"],
            sections=sections,
        )
        return send_file(buf, mimetype="application/pdf", as_attachment=True,
                         download_name=f"doctor-report-{frm}_{to}.pdf")
    return render_template("doctor/reports.html",
                           frm=frm, to=to, total=total, rows=rows,
                           by_status=by_status, by_priority=by_priority,
                           abnormal_count=abnormal_count)

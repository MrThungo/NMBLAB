import csv
import os
import uuid
from io import BytesIO, StringIO
from flask import (
    Blueprint, render_template, abort, send_file, request,
    redirect, url_for, flash, current_app, Response,
)
from flask_login import login_required, current_user
from werkzeug.utils import secure_filename

from ..extensions import db
from ..auth_utils import role_required
from ..models import Patient, TestRequest, TestRequestItem, TestCatalog, Notification, PRIORITIES
from ..services import log_audit

bp = Blueprint("patient", __name__, template_folder="../templates/patient")

ALLOWED_AVATAR_EXT = {".png", ".jpg", ".jpeg", ".gif", ".webp"}


@bp.before_request
@login_required
@role_required("patient")
def _gate():
    pass


def _my_patient():
    return Patient.query.filter_by(profile_id=current_user.id).first()


@bp.route("/")
def dashboard():
    p = _my_patient()
    released, pending_requests, recent_notifs = [], [], []
    counts = {"total": 0, "in_progress": 0, "released": 0}
    if p:
        all_reqs = TestRequest.query.filter_by(patient_id=p.id).all()
        counts["total"] = len(all_reqs)
        counts["released"] = sum(1 for r in all_reqs if r.status == "released")
        counts["in_progress"] = sum(1 for r in all_reqs if r.status not in ("released", "cancelled"))
        released = (TestRequest.query
                    .filter_by(patient_id=p.id, status="released")
                    .order_by(TestRequest.released_at.desc()).limit(5).all())
        pending_requests = (TestRequest.query
                            .filter(TestRequest.patient_id == p.id,
                                    TestRequest.status.notin_(("released", "cancelled")))
                            .order_by(TestRequest.created_at.desc()).limit(5).all())
    recent_notifs = (Notification.query.filter_by(user_id=current_user.id)
                     .order_by(Notification.created_at.desc()).limit(5).all())
    return render_template("patient/dashboard.html",
                           patient=p, recent=released, pending=pending_requests,
                           notifs=recent_notifs, counts=counts)


@bp.route("/results")
def results():
    p = _my_patient()
    rows = []
    if p:
        rows = (TestRequest.query
                .filter_by(patient_id=p.id, status="released")
                .order_by(TestRequest.released_at.desc()).all())
    return render_template("patient/results.html", patient=p, requests=rows)


@bp.route("/requests")
def requests_list():
    p = _my_patient()
    rows = []
    if p:
        rows = (TestRequest.query.filter_by(patient_id=p.id)
                .order_by(TestRequest.created_at.desc()).all())
    return render_template("patient/requests.html", requests=rows)


@bp.route("/requests/<request_id>/cancel", methods=["POST"])
def cancel_request(request_id):
    p = _my_patient()
    req = db.session.get(TestRequest, request_id)
    if not (p and req and req.patient_id == p.id):
        abort(404)
    if req.status not in ("submitted",):
        flash("Only submitted requests can be cancelled.", "error")
    else:
        req.status = "cancelled"
        log_audit(current_user.id, "patient_cancel_request", "test_request", req.id)
        db.session.commit()
        flash(f"Request {req.request_number} cancelled.", "success")
    return redirect(url_for("patient.requests_list"))


@bp.route("/history.csv")
def history_csv():
    p = _my_patient()
    if not p:
        abort(404)
    out = StringIO()
    w = csv.writer(out)
    w.writerow(["request_number", "status", "priority", "created_at", "released_at",
                "test_code", "test_name", "result_value", "result_text", "units", "flag"])
    rows = (TestRequest.query.filter_by(patient_id=p.id)
            .order_by(TestRequest.created_at.desc()).all())
    for r in rows:
        if not r.items:
            w.writerow([r.request_number, r.status, r.priority,
                        r.created_at.isoformat(),
                        r.released_at.isoformat() if r.released_at else "",
                        "", "", "", "", "", ""])
        for it in r.items:
            w.writerow([
                r.request_number, r.status, r.priority,
                r.created_at.isoformat(),
                r.released_at.isoformat() if r.released_at else "",
                it.test.code, it.test.name,
                it.result_value if it.result_value is not None else "",
                it.result_text or "",
                it.test.units or "",
                it.abnormal_flag or "",
            ])
    return Response(out.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": "attachment;filename=my-lab-history.csv"})


@bp.route("/notifications")
def notifications():
    rows = (Notification.query.filter_by(user_id=current_user.id)
            .order_by(Notification.created_at.desc()).limit(100).all())
    return render_template("patient/notifications.html", rows=rows)


@bp.route("/notifications/mark-all-read", methods=["POST"])
def mark_all_read():
    Notification.query.filter_by(user_id=current_user.id, read=False).update({"read": True})
    db.session.commit()
    flash("All notifications marked as read.", "success")
    return redirect(url_for("patient.notifications"))


@bp.route("/book", methods=["GET", "POST"])
def book():
    p = _my_patient()
    if not p:
        abort(404)
    tests = TestCatalog.query.filter_by(active=True).order_by(TestCatalog.code).all()
    if request.method == "POST":
        priority = request.form.get("priority") or "routine"
        clinical_notes = request.form.get("clinical_notes") or ""
        test_ids = request.form.getlist("test_ids")
        if not test_ids:
            flash("Please select at least one test.", "error")
        elif priority not in PRIORITIES:
            flash("Invalid priority.", "error")
        else:
            req = TestRequest(
                request_number=TestRequest.generate_number(),
                patient_id=p.id,
                doctor_id=None,
                priority=priority,
                clinical_notes=clinical_notes,
            )
            db.session.add(req)
            db.session.flush()
            for tid in test_ids:
                db.session.add(TestRequestItem(request_id=req.id, test_id=tid))
            log_audit(current_user.id, "patient_book_request", "test_request", req.id)
            db.session.commit()
            flash(f"Booking {req.request_number} submitted.", "success")
            return redirect(url_for("patient.requests_list"))
    return render_template("patient/book.html", tests=tests, priorities=PRIORITIES)


@bp.route("/profile", methods=["GET", "POST"])
def profile():
    p = _my_patient()
    if not p:
        abort(404)
    if request.method == "POST":
        p.phone = request.form.get("phone") or None
        p.address = request.form.get("address") or None
        p.gender = request.form.get("gender") or None
        p.blood_type = request.form.get("blood_type") or None
        dob = request.form.get("date_of_birth")
        if dob:
            from datetime import date
            try:
                p.date_of_birth = date.fromisoformat(dob)
            except ValueError:
                pass
        # Avatar upload (optional)
        f = request.files.get("avatar")
        if f and f.filename:
            ext = os.path.splitext(f.filename)[1].lower()
            if ext not in ALLOWED_AVATAR_EXT:
                flash("Avatar must be PNG/JPG/GIF/WEBP.", "error")
            else:
                fname = f"{current_user.id}{ext}"
                f.save(os.path.join(current_app.config["AVATAR_UPLOAD_DIR"],
                                    secure_filename(fname)))
                current_user.avatar_url = url_for("static", filename=f"avatars/{fname}") + f"?v={uuid.uuid4().hex[:6]}"
        db.session.commit()
        flash("Profile updated.", "success")
        return redirect(url_for("patient.profile"))
    return render_template("patient/profile.html", patient=p)


@bp.route("/deactivate", methods=["POST"])
def deactivate():
    """Soft-delete: user marks their own account inactive. An admin must reactivate it."""
    from datetime import datetime
    from flask_login import logout_user
    confirm = (request.form.get("confirm") or "").strip().lower()
    if confirm != "deactivate":
        flash("Type 'deactivate' to confirm.", "error")
        return redirect(url_for("patient.profile"))
    current_user.is_deactivated = True
    current_user.deactivated_at = datetime.utcnow()
    log_audit(current_user.id, "self_deactivate", "user", current_user.id)
    db.session.commit()
    logout_user()
    flash("Your account has been deactivated. Contact an administrator to reactivate it.", "success")
    return redirect(url_for("public.landing"))


def _render_request_pdf(req):
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas
    buf = BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    c.setFont("Helvetica-Bold", 16); c.drawString(50, 800, "NMB-HLabSys — Lab Request")
    c.setFont("Helvetica", 10)
    c.drawString(50, 780, f"Request: {req.request_number}")
    c.drawString(50, 765, f"Patient: {req.patient.full_name}  MRN: {req.patient.mrn}")
    c.drawString(50, 750, f"Status: {req.status}   Priority: {req.priority}")
    c.drawString(50, 735, f"Created: {req.created_at:%Y-%m-%d %H:%M} UTC")
    if req.released_at:
        c.drawString(50, 720, f"Released: {req.released_at:%Y-%m-%d %H:%M} UTC")
    y = 695
    c.setFont("Helvetica-Bold", 11)
    c.drawString(50, y, "Test"); c.drawString(260, y, "Result")
    c.drawString(390, y, "Units"); c.drawString(460, y, "Flag")
    y -= 16; c.setFont("Helvetica", 10)
    for it in req.items:
        val = it.result_value if it.result_value is not None else (it.result_text or "—")
        c.drawString(50, y, f"{it.test.code} — {it.test.name}"[:45])
        c.drawString(260, y, str(val)[:18])
        c.drawString(390, y, (it.test.units or "")[:10])
        c.drawString(460, y, it.abnormal_flag or "")
        y -= 14
        if y < 60:
            c.showPage(); y = 800
    if req.clinical_notes:
        y -= 10
        c.setFont("Helvetica-Bold", 10); c.drawString(50, y, "Notes"); y -= 14
        c.setFont("Helvetica", 9)
        for line in (req.clinical_notes or "").splitlines() or [""]:
            c.drawString(50, y, line[:100]); y -= 12
            if y < 60: c.showPage(); y = 800
    c.showPage(); c.save()
    buf.seek(0)
    return buf


@bp.route("/results/<request_id>/pdf")
def result_pdf(request_id):
    p = _my_patient()
    req = db.session.get(TestRequest, request_id)
    if not (p and req and req.patient_id == p.id and req.status == "released"):
        abort(404)
    buf = _render_request_pdf(req)
    return send_file(buf, mimetype="application/pdf",
                     as_attachment=True, download_name=f"{req.request_number}-results.pdf")


@bp.route("/requests/<request_id>/pdf")
def request_pdf(request_id):
    """Export any of the patient's own requests (booking confirmation or results) as PDF."""
    p = _my_patient()
    req = db.session.get(TestRequest, request_id)
    if not (p and req and req.patient_id == p.id):
        abort(404)
    buf = _render_request_pdf(req)
    return send_file(buf, mimetype="application/pdf",
                     as_attachment=True, download_name=f"{req.request_number}.pdf")



# ---------- Patient reports + chart data ----------
@bp.route("/reports")
def reports():
    from flask import send_file
    from sqlalchemy import func
    from ..reports import build_report_pdf, parse_range
    p = _my_patient()
    frm, to, start, end = parse_range(request.args)
    rows = []
    by_category = []
    if p:
        rows = (TestRequest.query
                .filter(TestRequest.patient_id == p.id,
                        TestRequest.created_at.between(start, end))
                .order_by(TestRequest.created_at.desc()).all())
        by_category = (db.session.query(TestCatalog.category, func.count(TestRequestItem.id))
                       .join(TestRequestItem, TestRequestItem.test_id == TestCatalog.id)
                       .join(TestRequest, TestRequest.id == TestRequestItem.request_id)
                       .filter(TestRequest.patient_id == p.id,
                               TestRequest.created_at.between(start, end))
                       .group_by(TestCatalog.category).all())
    abnormal = sum(1 for r in rows for it in r.items if it.abnormal_flag)

    if request.args.get("format") == "pdf":
        sections = [{
            "heading": "Tests by category",
            "headers": ["Category", "Tests"],
            "rows": [[c or "—", n] for c, n in by_category] or [["No data", 0]],
        }]
        for r in rows:
            sections.append({
                "heading": f"{r.request_number} — {r.status} ({r.created_at:%Y-%m-%d})",
                "headers": ["Test", "Result", "Units", "Flag"],
                "rows": [[(it.test.code + " " + it.test.name)[:60],
                          str(it.result_value if it.result_value is not None
                              else (it.result_text or "—"))[:30],
                          (it.test.units or "")[:12],
                          (it.abnormal_flag or "").upper()] for it in r.items]
                        or [["No tests on request", "", "", ""]],
            })
        buf = build_report_pdf(
            f"Patient Lab History — {p.full_name if p else current_user.full_name}",
            subtitle=f"Range: {frm:%Y-%m-%d} \u2192 {to:%Y-%m-%d}",
            summary=[f"Total requests: <b>{len(rows)}</b>",
                     f"Abnormal results: <b>{abnormal}</b>"],
            sections=sections,
        )
        return send_file(buf, mimetype="application/pdf", as_attachment=True,
                         download_name=f"my-lab-report-{frm}_{to}.pdf")
    return render_template("patient/reports.html",
                           frm=frm, to=to, rows=rows,
                           by_category=by_category, abnormal=abnormal)


@bp.route("/dashboard-charts.json")
def dashboard_charts():
    """Aggregated chart data for the patient dashboard (Chart.js)."""
    from collections import defaultdict
    from flask import jsonify
    p = _my_patient()
    if not p:
        return jsonify({"trends": [], "abnormal": {}, "timeline": [], "by_category": {}})

    items = (db.session.query(TestRequestItem, TestRequest, TestCatalog)
             .join(TestRequest, TestRequest.id == TestRequestItem.request_id)
             .join(TestCatalog, TestCatalog.id == TestRequestItem.test_id)
             .filter(TestRequest.patient_id == p.id)
             .order_by(TestRequest.created_at.asc()).all())

    # Trends per test code (only numeric results)
    trends_map = defaultdict(lambda: {"label": "", "units": "", "low": None, "high": None,
                                      "points": []})
    abnormal_breakdown = {"normal": 0, "low": 0, "high": 0}
    by_category = defaultdict(int)

    for it, req, t in items:
        by_category[t.category or "Other"] += 1
        flag = (it.abnormal_flag or "").lower()
        if flag in ("low", "high"):
            abnormal_breakdown[flag] += 1
        elif it.result_value is not None or it.result_text:
            abnormal_breakdown["normal"] += 1
        if it.result_value is not None:
            d = trends_map[t.code]
            d["label"] = f"{t.code} — {t.name}"
            d["units"] = t.units or ""
            d["low"] = float(t.reference_low) if t.reference_low is not None else None
            d["high"] = float(t.reference_high) if t.reference_high is not None else None
            d["points"].append({
                "x": (it.captured_at or req.created_at).strftime("%Y-%m-%d"),
                "y": float(it.result_value),
                "flag": flag or None,
            })

    # Status timeline: count of requests created per month for the last 12 months
    from datetime import date
    today = date.today()
    months = []
    for i in range(11, -1, -1):
        y = today.year
        m = today.month - i
        while m <= 0:
            m += 12; y -= 1
        months.append(f"{y:04d}-{m:02d}")
    status_set = ["submitted", "samples_received", "in_progress",
                  "completed", "verified", "released", "cancelled"]
    timeline = {s: {m: 0 for m in months} for s in status_set}
    reqs = TestRequest.query.filter(TestRequest.patient_id == p.id).all()
    for r in reqs:
        key = r.created_at.strftime("%Y-%m")
        if key in timeline.get(r.status, {}):
            timeline[r.status][key] += 1

    return {
        "trends": [{"code": code, **d} for code, d in trends_map.items() if len(d["points"]) >= 1],
        "abnormal": abnormal_breakdown,
        "by_category": dict(by_category),
        "timeline": {
            "months": months,
            "series": [{"status": s, "data": [timeline[s][m] for m in months]} for s in status_set],
        },
    }

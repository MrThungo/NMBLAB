from flask import Blueprint, render_template, redirect, url_for, request, flash, abort
from flask_login import login_required, current_user
from datetime import datetime

from ..extensions import db
from ..auth_utils import role_required
from ..models import TestRequest, TestRequestItem
from ..services import verify_item, log_audit

bp = Blueprint("technician", __name__, template_folder="../templates/technician")


@bp.before_request
@login_required
@role_required("lab_technician")
def _gate():
    pass


@bp.route("/")
def dashboard():
    pending = (TestRequest.query
               .filter(TestRequest.status.in_(["submitted", "samples_received", "in_progress"]))
               .order_by(TestRequest.priority.desc(), TestRequest.created_at).all())
    return render_template("technician/dashboard.html", requests=pending)


@bp.route("/capture/<request_id>", methods=["GET", "POST"])
def capture(request_id):
    req = db.session.get(TestRequest, request_id)
    if not req:
        abort(404)
    if request.method == "POST":
        for item in req.items:
            val = request.form.get(f"value_{item.id}", "").strip()
            txt = request.form.get(f"text_{item.id}", "").strip()
            if val or txt:
                try:
                    item.result_value = float(val) if val else None
                except ValueError:
                    item.result_value = None
                item.result_text = txt or None
                item.captured_by = current_user.id
                item.captured_at = datetime.utcnow()
                item.status = "captured"
                if (item.result_value is not None
                        and item.test.reference_low is not None
                        and item.test.reference_high is not None):
                    if item.result_value < float(item.test.reference_low):
                        item.abnormal_flag = "low"
                    elif item.result_value > float(item.test.reference_high):
                        item.abnormal_flag = "high"
                    else:
                        item.abnormal_flag = None
        if req.status == "submitted":
            req.status = "samples_received"
        if any(i.status in ("captured", "verified") for i in req.items):
            req.status = "in_progress"
        if all(i.status in ("captured", "verified") for i in req.items):
            req.status = "completed"
        log_audit(current_user.id, "capture_results", "test_request", req.id)
        db.session.commit()
        flash("Results saved.", "success")
        return redirect(url_for("technician.dashboard"))
    return render_template("technician/capture.html", req=req)


@bp.route("/verify")
def verify_list():
    rows = (TestRequest.query.filter_by(status="completed")
            .order_by(TestRequest.created_at).all())
    return render_template("technician/verify.html", requests=rows)


@bp.route("/verify/<request_id>", methods=["POST"])
def verify_request(request_id):
    req = db.session.get(TestRequest, request_id)
    if not req:
        abort(404)
    try:
        for item in req.items:
            if item.status == "captured":
                verify_item(item, current_user.id)
    except ValueError as e:
        flash(str(e), "error")
        return redirect(url_for("technician.verify_list"))
    db.session.commit()
    flash(f"Request {req.request_number} verified.", "success")
    return redirect(url_for("technician.verify_list"))


# ---------- Technician reports ----------
@bp.route("/reports")
def reports():
    from flask import send_file
    from sqlalchemy import func
    from ..reports import build_report_pdf, parse_range
    from ..models import TestCatalog
    frm, to, start, end = parse_range(request.args)

    # Tests captured by this technician in range, grouped by category.
    by_cat = (db.session.query(TestCatalog.category, func.count(TestRequestItem.id))
              .join(TestRequestItem, TestRequestItem.test_id == TestCatalog.id)
              .filter(TestRequestItem.captured_by == current_user.id,
                      TestRequestItem.captured_at.between(start, end))
              .group_by(TestCatalog.category)
              .order_by(func.count(TestRequestItem.id).desc()).all())
    captured = (TestRequestItem.query
                .filter(TestRequestItem.captured_by == current_user.id,
                        TestRequestItem.captured_at.between(start, end)).count())
    verified = (TestRequestItem.query
                .filter(TestRequestItem.verified_by == current_user.id,
                        TestRequestItem.verified_at.between(start, end)).count())
    abnormal = (TestRequestItem.query
                .filter(TestRequestItem.captured_by == current_user.id,
                        TestRequestItem.captured_at.between(start, end),
                        TestRequestItem.abnormal_flag.in_(("low", "high"))).count())

    detail_rows = (db.session.query(TestCatalog.code, TestCatalog.name,
                                    func.count(TestRequestItem.id))
                   .join(TestRequestItem, TestRequestItem.test_id == TestCatalog.id)
                   .filter(TestRequestItem.captured_by == current_user.id,
                           TestRequestItem.captured_at.between(start, end))
                   .group_by(TestCatalog.code, TestCatalog.name)
                   .order_by(func.count(TestRequestItem.id).desc()).all())

    if request.args.get("format") == "pdf":
        sections = [
            {"heading": "Tests completed by category",
             "headers": ["Category", "Tests"],
             "rows": [[c or "—", n] for c, n in by_cat] or [["No data", 0]]},
            {"heading": "Per-test breakdown",
             "headers": ["Code", "Test", "Count"],
             "rows": [[code, name, n] for code, name, n in detail_rows]
                     or [["—", "No tests captured", 0]]},
        ]
        buf = build_report_pdf(
            f"Technician Report — {current_user.full_name or current_user.email}",
            subtitle=f"Range: {frm:%Y-%m-%d} \u2192 {to:%Y-%m-%d}",
            summary=[f"Tests captured: <b>{captured}</b>",
                     f"Tests verified (others): <b>{verified}</b>",
                     f"Abnormal results captured: <b>{abnormal}</b>"],
            sections=sections,
        )
        return send_file(buf, mimetype="application/pdf", as_attachment=True,
                         download_name=f"technician-report-{frm}_{to}.pdf")
    return render_template("technician/reports.html",
                           frm=frm, to=to, captured=captured, verified=verified,
                           abnormal=abnormal, by_cat=by_cat, detail_rows=detail_rows)

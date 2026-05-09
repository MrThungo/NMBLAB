from flask import Blueprint, render_template, request, redirect, url_for, flash, send_file
from flask_login import login_required, current_user
from sqlalchemy import func

from ..extensions import db
from ..auth_utils import role_required
from ..models import (
    TestRequest, TestRequestItem, Consumable, Supplier, TestCatalog, StockMovement,
)
from ..services import apply_stock_movement, log_audit
from ..reports import build_report_pdf, parse_range

bp = Blueprint("manager", __name__, template_folder="../templates/manager")


@bp.before_request
@login_required
@role_required("lab_manager", "admin")
def _gate():
    pass


@bp.route("/")
def dashboard():
    statuses = ["submitted", "samples_received", "in_progress", "completed", "verified", "released"]
    by_status = {s: TestRequest.query.filter_by(status=s).count() for s in statuses}
    low_stock = (Consumable.query
                 .filter(Consumable.current_stock <= Consumable.reorder_level)
                 .order_by(Consumable.current_stock).all())
    return render_template("manager/dashboard.html", by_status=by_status, low_stock=low_stock)


@bp.route("/catalog", methods=["GET", "POST"])
def catalog():
    if request.method == "POST":
        t = TestCatalog(
            code=request.form.get("code", "").strip().upper(),
            name=request.form.get("name", "").strip(),
            category=request.form.get("category", "").strip() or "General",
            units=request.form.get("units") or None,
            reference_low=request.form.get("reference_low") or None,
            reference_high=request.form.get("reference_high") or None,
            turnaround_hours=int(request.form.get("turnaround_hours") or 24),
        )
        db.session.add(t)
        log_audit(current_user.id, "add_test", "test_catalog", t.id)
        db.session.commit()
        flash(f"Added test {t.code}.", "success")
        return redirect(url_for("manager.catalog"))
    tests = TestCatalog.query.order_by(TestCatalog.code).all()
    return render_template("manager/catalog.html", tests=tests)


@bp.route("/inventory", methods=["GET", "POST"])
def inventory():
    if request.method == "POST":
        action = request.form.get("action")
        if action == "create":
            c = Consumable(
                sku=request.form.get("sku", "").strip().upper(),
                name=request.form.get("name", "").strip(),
                category=request.form.get("category") or "General",
                unit=request.form.get("unit") or "unit",
                reorder_level=int(request.form.get("reorder_level") or 10),
                current_stock=int(request.form.get("current_stock") or 0),
            )
            db.session.add(c)
            log_audit(current_user.id, "add_consumable", "consumable", c.id)
        elif action == "movement":
            m = StockMovement(
                consumable_id=request.form.get("consumable_id"),
                movement_type=request.form.get("movement_type"),
                quantity=int(request.form.get("quantity") or 0),
                notes=request.form.get("notes"),
                created_by=current_user.id,
            )
            db.session.add(m)
            db.session.flush()
            apply_stock_movement(m)
            log_audit(current_user.id, "stock_movement", "consumable", m.consumable_id,
                      {"type": m.movement_type, "qty": m.quantity})
        db.session.commit()
        flash("Inventory updated.", "success")
        return redirect(url_for("manager.inventory"))
    items = Consumable.query.order_by(Consumable.name).all()
    return render_template("manager/inventory.html", items=items)


@bp.route("/suppliers", methods=["GET", "POST"])
def suppliers():
    if request.method == "POST":
        s = Supplier(
            name=request.form.get("name", "").strip(),
            contact_name=request.form.get("contact_name"),
            email=request.form.get("email"),
            phone=request.form.get("phone"),
            address=request.form.get("address"),
        )
        db.session.add(s)
        log_audit(current_user.id, "add_supplier", "supplier", s.id)
        db.session.commit()
        flash("Supplier added.", "success")
        return redirect(url_for("manager.suppliers"))
    rows = Supplier.query.order_by(Supplier.name).all()
    return render_template("manager/suppliers.html", rows=rows)


@bp.route("/reports")
def reports():
    frm, to, start, end = parse_range(request.args)
    qs = TestRequest.query.filter(TestRequest.created_at.between(start, end))
    total = qs.count()
    released = qs.filter(TestRequest.status == "released").count()
    by_category = (db.session.query(TestCatalog.category, func.count(TestRequestItem.id))
                   .join(TestRequestItem, TestRequestItem.test_id == TestCatalog.id)
                   .join(TestRequest, TestRequest.id == TestRequestItem.request_id)
                   .filter(TestRequest.created_at.between(start, end))
                   .group_by(TestCatalog.category)
                   .order_by(func.count(TestRequestItem.id).desc()).all())
    low_stock = (Consumable.query
                 .filter(Consumable.current_stock <= Consumable.reorder_level)
                 .order_by(Consumable.current_stock).all())
    if request.args.get("format") == "pdf":
        sections = [{
            "heading": "Tests performed by category",
            "headers": ["Category", "Tests performed"],
            "rows": [[c or "—", n] for c, n in by_category] or [["No data", 0]],
        }, {
            "heading": "Low / reorder-level stock",
            "headers": ["SKU", "Item", "On hand", "Reorder level"],
            "rows": [[c.sku, c.name, c.current_stock, c.reorder_level] for c in low_stock]
                    or [["—", "All consumables above reorder level", "", ""]],
        }]
        buf = build_report_pdf(
            "Laboratory Manager Report",
            subtitle=f"Range: {frm:%Y-%m-%d} \u2192 {to:%Y-%m-%d}",
            summary=[f"Total requests in range: <b>{total}</b>",
                     f"Released in range: <b>{released}</b>",
                     f"Distinct categories worked: <b>{len(by_category)}</b>"],
            sections=sections,
        )
        return send_file(buf, mimetype="application/pdf", as_attachment=True,
                         download_name=f"manager-report-{frm}_{to}.pdf")
    return render_template("manager/reports.html", total=total, released=released,
                           by_category=by_category, low_stock=low_stock,
                           frm=frm, to=to)

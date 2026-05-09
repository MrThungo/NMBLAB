"""Business logic shared across blueprints."""
import json
from datetime import datetime
from .extensions import db
from .models import (
    Notification, AuditLog, StockMovement, Consumable, User, UserRole,
    TestRequest, TestRequestItem,
)


def log_audit(actor_id, action, entity_type=None, entity_id=None, details=None):
    db.session.add(AuditLog(
        actor_id=actor_id, action=action,
        entity_type=entity_type, entity_id=entity_id,
        details=json.dumps(details) if details else None,
    ))


def notify(user_id, title, body=None, link=None):
    db.session.add(Notification(user_id=user_id, title=title, body=body, link=link))


def notify_admins(title, body=None, link=None):
    admin_ids = (
        db.session.query(UserRole.user_id).filter_by(role="admin").all()
    )
    for (uid,) in admin_ids:
        notify(uid, title, body, link)


def apply_stock_movement(movement: StockMovement):
    cons = db.session.get(Consumable, movement.consumable_id)
    if not cons:
        return
    if movement.movement_type == "in":
        cons.current_stock += movement.quantity
    elif movement.movement_type == "out":
        cons.current_stock = max(0, cons.current_stock - movement.quantity)
    else:
        cons.current_stock = movement.quantity


def release_request(req: TestRequest, actor_id):
    req.status = "released"
    req.released_at = datetime.now()
    if req.patient and req.patient.profile_id:
        notify(req.patient.profile_id,
               "New test results available",
               f"Results for request {req.request_number} have been released.",
               "/patient/results")
    if req.doctor_id:
        notify(req.doctor_id,
               "Request released",
               f"Request {req.request_number} was released to the patient.",
               "/doctor/requests")
    log_audit(actor_id, "release_request", "test_request", req.id)


def verify_item(item: TestRequestItem, actor_id):
    if item.captured_by and item.captured_by == actor_id:
        raise ValueError("A technician cannot verify their own captured results.")
    item.verified_by = actor_id
    item.verified_at = datetime.now()
    item.status = "verified"
    req = item.request
    if all(i.status == "verified" for i in req.items):
        req.status = "verified"
        if req.doctor_id:
            notify(req.doctor_id,
                   "Results verified",
                   f"Request {req.request_number} is verified and ready to release.",
                   f"/doctor/requests/{req.id}")
        else:
            # patient self-booking — auto release on verification
            release_request(req, actor_id)
    log_audit(actor_id, "verify_item", "test_request_item", item.id)

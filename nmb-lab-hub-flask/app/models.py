"""SQLAlchemy models."""
from __future__ import annotations
import uuid
from datetime import datetime
from werkzeug.security import generate_password_hash, check_password_hash
from flask_login import UserMixin
from sqlalchemy import (
    Column, String, Boolean, DateTime, Date, Integer, Numeric, ForeignKey, Text, Index,
)
from sqlalchemy.orm import relationship

from .extensions import db


def _uuid():
    return str(uuid.uuid4())


ROLES = ("admin", "lab_manager", "doctor", "lab_technician", "patient")
ROLE_LABELS = {
    "admin": "Administrator",
    "lab_manager": "Lab Manager",
    "doctor": "Doctor",
    "lab_technician": "Lab Technician",
    "patient": "Patient",
}
REQUEST_STATUSES = (
    "submitted", "samples_received", "in_progress",
    "completed", "verified", "released", "cancelled",
)
PRIORITIES = ("routine", "urgent", "stat")
ITEM_STATUSES = ("pending", "in_progress", "captured", "verified")
STOCK_MOVEMENT_TYPES = ("in", "out", "adjustment")


class User(db.Model, UserMixin):
    __tablename__ = "users"
    id = Column(String(36), primary_key=True, default=_uuid)
    email = Column(String(255), nullable=False, unique=True, index=True)
    password_hash = Column(String(255), nullable=False)
    full_name = Column(String(255))
    phone = Column(String(50))
    avatar_url = Column(String(500))
    must_change_password = Column(Boolean, nullable=False, default=True)
    is_blocked = Column(Boolean, nullable=False, default=False)
    is_deactivated = Column(Boolean, nullable=False, default=False)
    deactivated_at = Column(DateTime)
    last_seen = Column(DateTime)
    created_at = Column(DateTime, default=datetime.now, nullable=False)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now, nullable=False)

    user_roles = relationship("UserRole", backref="user", cascade="all, delete-orphan")
    patient_record = relationship(
        "Patient", backref="profile", uselist=False, foreign_keys="Patient.profile_id"
    )

    def set_password(self, raw):
        self.password_hash = generate_password_hash(raw)

    def check_password(self, raw):
        return check_password_hash(self.password_hash, raw)

    @property
    def roles(self):
        return [ur.role for ur in self.user_roles]

    @property
    def primary_role(self):
        order = ["admin", "lab_manager", "doctor", "lab_technician", "patient"]
        for r in order:
            if r in self.roles:
                return r
        return None

    @property
    def is_pending(self):
        return self.primary_role is None

    def has_role(self, role):
        return role in self.roles

    @property
    def is_active(self):  # Flask-Login hook
        return not self.is_blocked and not self.is_deactivated


class UserRole(db.Model):
    __tablename__ = "user_roles"
    id = Column(String(36), primary_key=True, default=_uuid)
    user_id = Column(String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    role = Column(String(32), nullable=False)
    created_at = Column(DateTime, default=datetime.now, nullable=False)
    __table_args__ = (db.UniqueConstraint("user_id", "role"),)


class Patient(db.Model):
    __tablename__ = "patients"
    id = Column(String(36), primary_key=True, default=_uuid)
    profile_id = Column(String(36), ForeignKey("users.id", ondelete="SET NULL"), unique=True)
    mrn = Column(String(64), nullable=False, unique=True)
    full_name = Column(String(255), nullable=False)
    date_of_birth = Column(Date)
    gender = Column(String(32))
    blood_type = Column(String(8))
    phone = Column(String(50))
    email = Column(String(255))
    address = Column(Text)
    created_by = Column(String(36), ForeignKey("users.id"))
    created_at = Column(DateTime, default=datetime.now, nullable=False)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now, nullable=False)


class TestCatalog(db.Model):
    __tablename__ = "test_catalog"
    id = Column(String(36), primary_key=True, default=_uuid)
    code = Column(String(32), nullable=False, unique=True)
    name = Column(String(255), nullable=False)
    category = Column(String(64), nullable=False)
    units = Column(String(32))
    reference_low = Column(Numeric(12, 3))
    reference_high = Column(Numeric(12, 3))
    reference_text = Column(Text)
    turnaround_hours = Column(Integer, nullable=False, default=24)
    active = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime, default=datetime.now, nullable=False)


class TestRequest(db.Model):
    __tablename__ = "test_requests"
    id = Column(String(36), primary_key=True, default=_uuid)
    request_number = Column(String(64), nullable=False, unique=True)
    patient_id = Column(String(36), ForeignKey("patients.id"), nullable=False)
    doctor_id = Column(String(36), ForeignKey("users.id"), nullable=True)  # nullable for patient self-bookings
    status = Column(String(32), nullable=False, default="submitted")
    priority = Column(String(16), nullable=False, default="routine")
    clinical_notes = Column(Text)
    released_at = Column(DateTime)
    created_at = Column(DateTime, default=datetime.now, nullable=False)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now, nullable=False)

    patient = relationship("Patient", backref="requests")
    doctor = relationship("User", foreign_keys=[doctor_id])
    items = relationship("TestRequestItem", backref="request", cascade="all, delete-orphan")

    @staticmethod
    def generate_number():
        return "REQ-" + datetime.now().strftime("%Y%m%d") + "-" + uuid.uuid4().hex[:6]


class TestRequestItem(db.Model):
    __tablename__ = "test_request_items"
    id = Column(String(36), primary_key=True, default=_uuid)
    request_id = Column(String(36), ForeignKey("test_requests.id", ondelete="CASCADE"), nullable=False)
    test_id = Column(String(36), ForeignKey("test_catalog.id"), nullable=False)
    status = Column(String(16), nullable=False, default="pending")
    result_value = Column(Numeric(12, 3))
    result_text = Column(Text)
    result_notes = Column(Text)
    abnormal_flag = Column(String(16))
    captured_by = Column(String(36), ForeignKey("users.id"))
    captured_at = Column(DateTime)
    verified_by = Column(String(36), ForeignKey("users.id"))
    verified_at = Column(DateTime)
    created_at = Column(DateTime, default=datetime.now, nullable=False)

    test = relationship("TestCatalog")


Index("idx_request_items_request", TestRequestItem.request_id)
Index("idx_requests_doctor", TestRequest.doctor_id)
Index("idx_requests_patient", TestRequest.patient_id)
Index("idx_requests_status", TestRequest.status)


class Supplier(db.Model):
    __tablename__ = "suppliers"
    id = Column(String(36), primary_key=True, default=_uuid)
    name = Column(String(255), nullable=False)
    contact_name = Column(String(255))
    email = Column(String(255))
    phone = Column(String(50))
    address = Column(Text)
    active = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime, default=datetime.now, nullable=False)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now, nullable=False)


class Consumable(db.Model):
    __tablename__ = "consumables"
    id = Column(String(36), primary_key=True, default=_uuid)
    sku = Column(String(64), nullable=False, unique=True)
    name = Column(String(255), nullable=False)
    category = Column(String(64), nullable=False)
    unit = Column(String(32), nullable=False, default="unit")
    supplier_id = Column(String(36), ForeignKey("suppliers.id", ondelete="SET NULL"))
    reorder_level = Column(Integer, nullable=False, default=10)
    current_stock = Column(Integer, nullable=False, default=0)
    unit_cost = Column(Numeric(12, 2))
    expiry_date = Column(Date)
    active = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime, default=datetime.now, nullable=False)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now, nullable=False)

    supplier = relationship("Supplier", backref="consumables")


class StockMovement(db.Model):
    __tablename__ = "stock_movements"
    id = Column(String(36), primary_key=True, default=_uuid)
    consumable_id = Column(String(36), ForeignKey("consumables.id", ondelete="CASCADE"), nullable=False)
    movement_type = Column(String(16), nullable=False)
    quantity = Column(Integer, nullable=False)
    notes = Column(Text)
    created_by = Column(String(36))
    created_at = Column(DateTime, default=datetime.now, nullable=False)


class Notification(db.Model):
    __tablename__ = "notifications"
    id = Column(String(36), primary_key=True, default=_uuid)
    user_id = Column(String(36), nullable=False, index=True)
    title = Column(String(255), nullable=False)
    body = Column(Text)
    link = Column(String(500))
    read = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime, default=datetime.now, nullable=False)


class AuditLog(db.Model):
    __tablename__ = "audit_logs"
    id = Column(String(36), primary_key=True, default=_uuid)
    actor_id = Column(String(36))
    action = Column(String(64), nullable=False)
    entity_type = Column(String(64))
    entity_id = Column(String(36))
    details = Column(Text)
    created_at = Column(DateTime, default=datetime.now, nullable=False, index=True)

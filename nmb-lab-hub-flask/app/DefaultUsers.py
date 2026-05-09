from .extensions import db
from .models import User, UserRole, Patient, TestCatalog


# Emails of seeded demo accounts. These accounts are exempt from the
# "must change password on first login" enforcement popover.
DEFAULT_USER_EMAILS = {
    "admin@nmbhlab.com",
    "doctor@nmbhlab.com",
    "tech@nmbhlab.com",
    "manager@nmbhlab.com",
    "patient@nmbhlab.com",
}


CATALOG = [
    ("CBC", "Complete Blood Count",      "Haematology", None,    None, None,  24),
    ("HGB", "Haemoglobin",               "Haematology", "g/dL",  12.0, 17.5,  4),
    ("WBC", "White Blood Cells",         "Haematology", "10^9/L", 4.0, 11.0,  4),
    ("PLT", "Platelet Count",            "Haematology", "10^9/L", 150,  450,  4),
    ("INR", "Internat. Normal. Ratio",   "Coagulation", "",       0.8, 1.2,   6),
    ("GLU", "Fasting Glucose",           "Chemistry",   "mmol/L", 3.9, 5.5,   4),
    ("CRE", "Creatinine",                "Chemistry",   "umol/L", 60,  110,   8),
    ("ALT", "Alanine Aminotransferase",  "Chemistry",   "U/L",    7,   56,    8),
    ("AST", "Aspartate Aminotransferase","Chemistry",   "U/L",    10,  40,    8),
    ("CHO", "Total Cholesterol",         "Chemistry",   "mmol/L", 0,   5.2,   8),
    ("TSH", "Thyroid Stim. Hormone",     "Endocrine",   "mIU/L",  0.4, 4.0,  12),
    ("HIV", "HIV Screen",                "Serology",    "",       None,None, 24),
    ("URN", "Urinalysis",                "Urine",       "",       None,None,  6),
]


def create_default_users():
    users = [
        {"email": "admin@nmbhlab.com",   "password": "Admin@123",   "roles": ["admin"],          "name": "System Admin"},
        {"email": "doctor@nmbhlab.com",  "password": "Doctor@123",  "roles": ["doctor"],         "name": "Group Doctor"},
        {"email": "tech@nmbhlab.com",    "password": "Tech@123",    "roles": ["lab_technician"], "name": "Lab Technician"},
        {"email": "manager@nmbhlab.com", "password": "Manager@123", "roles": ["lab_manager"],    "name": "Lab Manager"},
        {"email": "patient@nmbhlab.com", "password": "Patient@123", "roles": ["patient"],        "name": "Jane Patient"},
    ]

    for u in users:
        existing = User.query.filter_by(email=u["email"]).first()
        if not existing:
            # Default seeded accounts are exempt from forced password change.
            user = User(email=u["email"], full_name=u["name"], must_change_password=False)
            user.set_password(u["password"])
            db.session.add(user)
            db.session.flush()
            for role in u["roles"]:
                db.session.add(UserRole(user_id=user.id, role=role))
            if "patient" in u["roles"]:
                db.session.add(Patient(
                    profile_id=user.id, mrn="MRN-" + user.id[:8],
                    full_name=u["name"], email=u["email"],
                ))
        else:
            # Make sure existing seeded accounts stay exempt across upgrades.
            if existing.must_change_password:
                existing.must_change_password = False

    # Drop any legacy super_admin role rows from older databases.
    UserRole.query.filter_by(role="super_admin").delete()

    # Seed test catalog if empty so patients/doctors have tests to pick.
    if not TestCatalog.query.first():
        for code, name, cat, units, lo, hi, tat in CATALOG:
            db.session.add(TestCatalog(
                code=code, name=name, category=cat, units=units,
                reference_low=lo, reference_high=hi,
                turnaround_hours=tat, active=True,
            ))

    db.session.commit()
    db.session.close()
    print("Default users + test catalog ensured.")

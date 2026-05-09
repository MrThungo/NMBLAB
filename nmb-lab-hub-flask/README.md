# NMB-HLabSys — Nelson Mandela Bay Haematology Lab System

Pure **Flask + Jinja + Tailwind CSS** (Tailwind via the official CDN — no React,
no Vite, no Node build step). SQLite by default, drop-in Postgres via
`DATABASE_URL`.

## What's new in this build

- **React + Vite removed.** UI is server-rendered Jinja with Tailwind utilities
  and a small vanilla-JS notification bell.
- **Public landing page** at `/` — transparent top bar, full-viewport hero with
  a background video (graceful fallback to image) and a soft box-shadow fade
  into the page below.
- **Generic registration flow.** Anyone who signs up is created as a *pending
  user* with no role. Every admin receives a notification, then assigns the
  user a role from **Admin → Users** (doctor / lab technician / lab manager /
  admin / patient).
- **Pending users** see a friendly waiting screen until an admin grants access.
- Patient self-service (book a request directly from the patient dashboard once
  the role is granted), doctor request release flow, technician capture/verify,
  manager catalog/inventory/suppliers/reports, admin user management & audit
  log — all unchanged behavior, polished UI.

## Quick start

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
flask --app wsgi:app seed       # creates the demo accounts
flask --app wsgi:app run        # http://localhost:5000
```

### Demo accounts (after `seed`)

| Role            | Email                       | Password    |
| --------------- | --------------------------- | ----------- |
| Admin           | admin@nmb.example.com             | admin123    |
| Lab manager     | manager@nmb.example.com           | manager123  |
| Doctor          | doctor@nmb.example.com            | doctor123   |
| Lab technician  | technician@nmb.example.com        | tech123     |
| Patient         | patient@nmb.example.com           | patient123  |

## Background media on the landing page

Drop your own clip at `app/static/media/hero.mp4` (and an optional poster at
`app/static/media/hero.jpg`) — the landing page picks them up automatically.
Until then, a Pexels-hosted lab clip is used as the source.

## Project layout

```
app/
  __init__.py          app factory
  extensions.py        SQLAlchemy
  models.py            DB models (User, UserRole, Patient, TestRequest, …)
  auth_utils.py        @role_required decorator
  services.py          notify(), audit, release_request(), verify_item()
  seed.py              demo data
  blueprints/
    auth.py            login / signup / logout / pending
    public.py          landing page
    admin.py           users + role assignment + audit log
    doctor.py          requests, capture preview, release
    patient.py         my results, book test, PDF download
    technician.py      capture + verify
    manager.py         catalog / inventory / suppliers / reports
    api.py             /api/notifications JSON
  templates/           Jinja (Tailwind via CDN)
  static/
    css/app.css        small extras on top of Tailwind
    js/app.js          notification bell + tiny UX helpers
    media/             optional hero.mp4 / hero.jpg
```

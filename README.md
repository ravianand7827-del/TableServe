# TableServe — QR restaurant ordering starter

A cloud-deployable Flask application with table-specific QR URLs, customer menu/cart, transactional order creation, live Socket.IO events, staff/admin dashboard, kitchen display, service requests and review capture.

## Run locally (Windows PowerShell)

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
Copy-Item .env.example .env
```

For local testing, leave `DATABASE_URL` unset to use SQLite. The app loads `.env` automatically. Generate an admin password hash:

```powershell
python -c "from werkzeug.security import generate_password_hash; print(generate_password_hash('ChangeMe-Strong-Password'))"
```

Put the hash in `.env` as `ADMIN_PASSWORD_HASH=...`, set a random `SECRET_KEY`, then run:

```powershell
python app.py
```

Open `http://127.0.0.1:5000`. Staff login is `/login`. Five demo tables (01–05) and sample menu items are created automatically. Admin can download each table QR code from the dashboard. The app loads the `.env` file automatically.

## Cloud deployment

1. Create a managed PostgreSQL database and a Python web service (or deploy the included Dockerfile).
2. Set `DATABASE_URL` to the provider's PostgreSQL connection string, `SECRET_KEY` to a long random value, `ADMIN_USER`, and `ADMIN_PASSWORD_HASH`.
3. Set `CORS_ORIGINS` to your exact HTTPS domain.
4. Deploy and verify `/health` returns `{"status":"ok"}`.
5. Sign in at `/login`, add your actual menu and tables, and download/print the QR code for each table.
6. Test with multiple phones on mobile data and Wi-Fi before opening to customers.

## Concurrency and production notes

- Each order is saved in one database transaction; prices are re-read from the database, not trusted from the browser.
- PostgreSQL is recommended for cloud deployment. SQLite is only for local development.
- Socket.IO is used for live dashboard notifications. The included single-worker eventlet deployment is a starting configuration. For horizontal scaling/multiple workers, configure a shared Socket.IO message queue (such as Redis) and use a production-supported async worker setup.
- A 100-simultaneous-customer target must be validated with load tests against the selected hosting plan/database. It is not a guaranteed capacity claim.
- Configure HTTPS, backups, database access restrictions, secrets, monitoring, and a tested restore process before production.
- Add CSRF protection, stronger staff roles, audit logs, abuse controls, privacy/retention policy and payment integration before public production use.

## WhatsApp

The app collects a customer's optional WhatsApp number and provides an on-site review page after staff marks an order Served. Actual automated WhatsApp delivery is **not enabled** in this starter: it requires a WhatsApp Business Platform account, approved message template, customer opt-in, webhook/worker integration and credentials. Do not send unsolicited messages. The admin route currently logs review-message eligibility only.

## Main routes

- `/` — landing page
- `/t/<table-token>` — customer menu
- `/login` — staff login
- `/admin` — admin/order/menu/table dashboard
- `/kitchen` — kitchen display
- `/health` — health check

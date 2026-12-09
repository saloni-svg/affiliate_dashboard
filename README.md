# DigitalRyze Affiliate Portal (Python / Flask)

Two connected dashboards in one app, sharing one database:

- **Affiliate portal**: each affiliate signs in and sees only their own clients, monthly statements, payouts, referral link and account details.
- **Admin console**: the DigitalRyze team manages affiliates, referrals, client payments, commission statements, payouts, reports, the audit log and program settings.

Each has its own address and sign-in page:

| Who | Dashboard | Sign-in page | Share it with |
|---|---|---|---|
| Affiliates | `/` (https://affiliates.digitalryze.com) | `/login` (also has the "Apply" link) | all affiliates and new partners |
| DigitalRyze team | `/admin` (https://affiliates.digitalryze.com/admin) | `/admin/login` | the team only |

Each sign-in page only accepts its own kind of account, and each dashboard sends the other kind back
to their own sign-in page. One browser can be signed in to both at once. The old `/partner` and `/partner/login`
addresses redirect to `/` and `/login`.

The server does every calculation and permission check. The browser only displays what the server sends it.

## Commission rules built in

| Total eligible revenue in a month | Rate (applied to the whole month) |
|---|---|
| Up to ₹1,00,000 | 10% |
| ₹1,00,001 – ₹3,00,000 | 12.5% |
| ₹3,00,001 – ₹5,00,000 | 15% |
| ₹5,00,001 – ₹10,00,000 | 17.5% |
| Above ₹10,00,000 | 20% |

- **Eligible revenue** = payment received − GST − ad spend passed to Google/Meta − other pass-through costs.
- Refunds are recorded as negative revenue in the month they are entered.
- Commission is lifetime recurring: it is calculated every month the referred clients pay.
- Approving a statement locks it. Later corrections are made as adjustments on a later month, and each adjustment needs a reason.
- Payouts are due within 15 business days of month close. The minimum payout is ₹1,000; smaller amounts carry forward. TDS can be recorded on each payout.
- The tiers, payout days, minimum payout and referral link base can all be changed under **Settings** in the admin console.

## Run it on your computer

You need **Python 3.10 or newer** ([python.org](https://www.python.org/downloads/)).

```bash
cd affiliate_dashboard        # or wherever you cloned/unzipped the project

# 1. Create a virtual environment (one time)
python -m venv .venv
# Windows:
.venv\Scripts\activate
# macOS / Linux:
source .venv/bin/activate

# 2. Install Flask (one time)
pip install -r requirements.txt

# 3. Start the app
python backend/app.py
```

Open **http://127.0.0.1:5000/** (affiliates) or **http://127.0.0.1:5000/admin/login** (team) in your browser.

On the first run the app creates the database at `backend/instance/portal.db`, an admin login and a sample program so every screen has data:

| Who | Email | Password |
|---|---|---|
| Admin (sign in at `/admin/login`) | `zafar@digitalryze.com` | `ChangeMe@123` |
| Sample affiliate (sign in at `/login`) | `rohan.mehta@example.com` (also `priya.nair@…`, `arjun.k@…`, `sneha@growthcircle.example`) | `Partner@123` |

**Change the admin password** in Settings before real use, and clear the sample data with Settings → **Clear all data**.

To start with an empty program instead, set `LOAD_SAMPLE=0` before the first run (see below).

## Settings (environment variables)

| Variable | Default | What it does |
|---|---|---|
| `ADMIN_EMAIL` / `ADMIN_PASSWORD` | `zafar@digitalryze.com` / `ChangeMe@123` | First admin login, created only when the database has no users |
| `LOAD_SAMPLE` | `1` | `0` = start with no sample data |
| `DATABASE_URL` | not set | PostgreSQL address (Supabase). When set, the app uses it instead of SQLite |
| `DATABASE` | `backend/instance/portal.db` | Location of the SQLite database file (used when `DATABASE_URL` isn't set) |
| `APP_TIMEZONE` | `Asia/Kolkata` | Time zone for "today", month boundaries and audit times |
| `SECRET_KEY` | random, saved in `backend/instance/secret_key` | Signs login sessions |
| `PORT` / `HOST` | `5000` / `127.0.0.1` | Where `python backend/app.py` listens |
| `SESSION_COOKIE_SECURE` | `0` | Set to `1` when the site is served over HTTPS |
| `SMTP_HOST` / `SMTP_PORT` | not set / `465` | Mail server for password-reset emails (e.g. `smtp.hostinger.com`). Port 465 uses SSL; 587 uses STARTTLS |
| `SMTP_USER` / `SMTP_PASSWORD` | not set | Login for that mail server |
| `SMTP_FROM` | same as `SMTP_USER` | Sender address on reset emails, e.g. `partners@digitalryze.com` |

Example (macOS/Linux): `LOAD_SAMPLE=0 ADMIN_PASSWORD='Str0ng!Pass' python backend/app.py`
Example (Windows PowerShell): `$env:LOAD_SAMPLE="0"; python backend/app.py`

## Useful commands

```bash
python backend/seed.py --sample                           # replace all data with the sample program
python backend/seed.py --wipe                             # delete all program data (keeps admin logins)
python backend/seed.py --create-admin you@digitalryze.com 'YourPass123'   # add another admin

pip install -r requirements-dev.txt
python -m pytest -q                               # run the tests (commission rules, logins, permissions, workflow)
TEST_DATABASE_URL=postgresql://... python -m pytest -q   # same tests against an EMPTY throwaway Postgres database
```

## Folder layout

```
drz-affiliate-portal/
├── backend/                Python / Flask server
│   ├── app.py              Flask app: partner (/) and /admin dashboards, their sign-in pages, sign-out, password resets
│   ├── api.py              JSON API: /api/state and every action, with role checks and validation
│   ├── commission.py       Commission engine (tiers, monthly statements, rounding, payout dates)
│   ├── services.py         Shared database operations (ledger, approvals, audit log)
│   ├── auth.py             Sessions, current user, CSRF protection
│   ├── db.py               Database connection (SQLite or Postgres), schema setup, default settings
│   ├── schema.sql          Database tables (SQLite)
│   ├── schema_pg.sql       The same tables for PostgreSQL / Supabase
│   ├── timeutil.py         Today's date and time in India time, even on UTC servers
│   ├── seed.py             Sample data and maintenance commands
│   ├── config.py           Configuration (reads environment variables)
│   ├── wsgi.py             Entry point for production servers and Vercel
│   ├── instance/           Local SQLite database and secret key (not committed to git)
│   └── tests/              pytest tests
├── frontend/               What the browser gets
│   ├── templates/          login.html, forgot.html, reset.html, app.html (HTML pages, filled in by Flask)
│   └── static/             css/style.css, js/app.js (the dashboards' screens), img/ (logos, favicon)
├── requirements.txt        Python packages
├── pyproject.toml, vercel.json, .python-version, .vercelignore   Vercel settings
└── README.md
```

The frontend isn't a separate app: Flask (backend) serves the pages and files in `frontend/`,
and `frontend/static/js/app.js` gets its data from the backend's `/api/...` routes.

## How the two dashboards connect

```
Affiliate submits a referral ──► Admin approves it ──► Client created and assigned to that affiliate
Admin records client payments ──► Engine totals the month ──► Tier and commission calculated
Month closes ──► Admin reviews, adjusts and approves ──► Statement locked ──► Payout created and marked paid
Every step appears in the affiliate's portal immediately and is written to the audit log.
```

Security built in:
- Passwords are hashed.
- The server sends each affiliate only their own records.
- Admin-only actions are refused for affiliate logins.
- Every change is checked against a CSRF token.
- Rejected affiliates can't sign in.
- Partners and the team sign in on separate pages; each page refuses the other kind of account.
- Admins can preview any affiliate's portal using "Preview as".

## Putting it online (Vercel + Supabase)

The live site runs on Vercel, with the data in a Supabase (PostgreSQL) database. Vercel can't keep
files, so SQLite is only for running on your own computer.

**1. Supabase**
1. Create a project at supabase.com. Choose the region **South Asia (Mumbai)** and note the database password.
2. Click **Connect**, find **Transaction pooler**, and copy its URI (port **6543**). Replace `[YOUR-PASSWORD]` with the database password.
   Use the pooler address, not the "Direct connection" one.
3. Nothing else to set up: the app creates its tables on first start and locks them away from Supabase's public API.
   On the free plan Supabase pauses a project after a week without activity; use the Pro plan for the live portal.

**2. Vercel**
1. Push this folder to a GitHub repository and import it at vercel.com → **Add New → Project**. No build settings are needed.
2. Before the first deploy, add these under **Settings → Environment Variables**:

| Variable | Value |
|---|---|
| `DATABASE_URL` | the Supabase transaction pooler URI from step 1.2 |
| `SECRET_KEY` | a long random string, e.g. the output of `python3 -c "import secrets; print(secrets.token_hex(32))"` |
| `ADMIN_EMAIL` | the first admin's email |
| `ADMIN_PASSWORD` | a strong password for that admin |
| `LOAD_SAMPLE` | `0` (otherwise the live database starts with the sample affiliates) |

3. Deploy. The app refuses to start on Vercel if `DATABASE_URL`, `SECRET_KEY` or a non-default `ADMIN_PASSWORD` is missing,
   and the error says which one.
4. `vercel.json` runs the app in Mumbai (`bom1`), next to the database. Commercial use needs Vercel's Pro plan.

**Other hosts.** Any server works too: `waitress-serve --port=8000 backend.wsgi:app` or `gunicorn -w 2 -b 0.0.0.0:8000 backend.wsgi:app` (from the project folder)
behind HTTPS with `SESSION_COOKIE_SECURE=1`, with either `DATABASE_URL` or a backed-up `backend/instance/portal.db`.

## Forgotten passwords

Partners click **Forgot password?** on the sign-in page and enter their email. They get a one-time link
to choose a new password (it works for 60 minutes); the old password stops working as soon as the new one is saved.

- **With email set up** (`SMTP_*` settings above), the link is emailed automatically.
- **Without email**, the request appears under **Needs your attention** in the admin console. Click **Send link**,
  then **Reset link** next to the partner, and send them the link it shows (it works for 24 hours).

Admins can also create a reset link for any partner at any time from **Affiliates → Reset link**.

**Admins** have the same **Forgot password?** link on the team sign-in page (`/admin/forgot-password`).
With email set up, the link is emailed. Without email, the request appears under **Needs your attention**
for the *other* admins, who click **Send link** and pass it on. If you are the only admin and email isn't
set up, reset your password from a computer that can reach the database:

```bash
DATABASE_URL='postgresql://...' python backend/seed.py --set-password you@digitalryze.com 'NewPassword123'
```

## Not included yet

- Emails other than password-reset links, such as "your statement is approved".
- Automatic import from your billing or CRM system. Use **Revenue → Import CSV** for now.
- Click tracking on the referral link itself: `?ref=CODE` is shown, but your website has to record it.

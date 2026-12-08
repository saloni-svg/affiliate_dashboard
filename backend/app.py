"""DigitalRyze Affiliate Portal — Flask app.

Run:  python backend/app.py      then open http://127.0.0.1:5000
"""
import os
import re
import secrets

from flask import Flask, flash, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

import seed
import timeutil
from api import bp as api_bp
from auth import (check_csrf, csrf_token, current_user, home_url, login_url, request_portal, role_required,
                  sign_in_session, sign_out_session)
from config import DEFAULT_ADMIN_PASSWORD, FRONTEND_DIR, INSTANCE_DIR, Config
from db import close_db, get_db, init_schema, lock_for_setup, now_iso
from services import audit, new_id

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def create_app(overrides: dict | None = None) -> Flask:
    # The pages, CSS, JS and images live in ../frontend; this folder (backend/) holds the Python code.
    app = Flask(__name__, instance_path=INSTANCE_DIR, template_folder=os.path.join(FRONTEND_DIR, "templates"),
                static_folder=os.path.join(FRONTEND_DIR, "static"), static_url_path="/static")
    app.config.from_object(Config)
    if overrides:
        app.config.update(overrides)
    app.teardown_appcontext(close_db)
    app.register_blueprint(api_bp)
    app.jinja_env.globals["csrf_token"] = csrf_token

    def asset(filename):
        """Static file address with a version that changes whenever the file does,
        so browsers load the new CSS/JS after an update instead of a cached copy."""
        try:
            v = int(os.path.getmtime(os.path.join(app.static_folder, filename)))
        except OSError:
            v = 0
        return url_for("static", filename=filename, v=v)
    app.jinja_env.globals["asset"] = asset

    with app.app_context():
        bootstrap(app)

    @app.after_request
    def security_headers(resp):
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("X-Frame-Options", "DENY")
        resp.headers.setdefault("Referrer-Policy", "same-origin")
        return resp

    @app.before_request
    def csrf_for_forms():
        if request.method == "POST" and not request.path.startswith("/api/"):
            if not check_csrf(request.form.get("csrf")):
                flash("Your form expired. Please try again.")
                return redirect(request.path)

    # ------------------------------------------------------------ pages
    # Affiliates use /partner (sign in at /partner/login); the team uses /admin (/admin/login).
    @app.get("/")
    def index():
        user = current_user()
        return redirect(home_url(user) if user else url_for("partner_login"))

    @app.get("/partner")
    @role_required("affiliate")
    def partner_home():
        return render_template("app.html", user=current_user())

    @app.get("/admin")
    @role_required("admin")
    def admin_home():
        return render_template("app.html", user=current_user())

    @app.route("/partner/login", methods=["GET", "POST"])
    def partner_login():
        return sign_in("affiliate")

    @app.route("/admin/login", methods=["GET", "POST"])
    def admin_login():
        return sign_in("admin")

    @app.get("/login")
    def login():
        """Old shared sign-in address: send people to the partner sign-in."""
        return redirect(url_for("partner_login"))

    def sign_in(role):
        """Sign-in page for one audience. Each page only accepts its own kind of account."""
        user = current_user()
        if request.method == "GET" and user and user["role"] == role:
            return redirect(home_url(user))
        if request.method == "POST":
            email = request.form.get("email", "").strip().lower()
            row = get_db().execute(
                """SELECT u.*, a.status AS aff_status FROM users u
                   LEFT JOIN affiliates a ON a.id = u.affiliate_id WHERE u.email = ?""", (email,)).fetchone()
            if not row or not check_password_hash(row["password_hash"], request.form.get("password", "")):
                flash("Email or password is incorrect.")
            elif row["role"] != role:
                if role == "affiliate":
                    flash("This sign-in is for partners. DigitalRyze team members sign in at /admin/login.")
                else:
                    flash("This sign-in is for the DigitalRyze team. Partners sign in at /partner/login.")
            elif row["role"] == "affiliate" and row["aff_status"] == "rejected":
                flash("This affiliate application was not approved. Contact the DigitalRyze partner team.")
            else:
                sign_in_session(role, row["id"])
                nxt = request.args.get("next", "")
                home = url_for("admin_home" if role == "admin" else "partner_home")
                return redirect(nxt if nxt.startswith("/") and not nxt.startswith("//") else home)
        return render_template("login.html", team=role == "admin")

    @app.post("/logout")
    def logout():
        role = request_portal() or "affiliate"
        sign_out_session(role)
        return redirect(login_url(role))

    @app.route("/apply", methods=["GET", "POST"])
    def apply():
        """Public application form: creates a pending affiliate the admin can approve."""
        form = request.form
        if request.method == "POST":
            name, email = form.get("name", "").strip(), form.get("email", "").strip().lower()
            pw = form.get("password", "")
            db = get_db()
            error = None
            if not name or not EMAIL_RE.match(email):
                error = "Enter your name and a valid email."
            elif len(pw) < 8:
                error = "Choose a password of at least 8 characters."
            elif db.execute("SELECT 1 FROM users WHERE email = ?", (email,)).fetchone() or \
                    db.execute("SELECT 1 FROM affiliates WHERE lower(email) = ?", (email,)).fetchone():
                error = "An account with this email already exists. Sign in instead."
            if error:
                flash(error)
                return render_template("apply.html", form=form)
            aid = new_id("a")
            code = "AFF" + secrets.token_hex(3).upper()
            db.execute("""INSERT INTO affiliates(id, name, email, phone, code, status, joined, note)
                          VALUES (?,?,?,?,?, 'pending', ?, ?)""",
                       (aid, name[:60], email, form.get("phone", "").strip()[:20], code, timeutil.today().isoformat(),
                        form.get("about", "").strip()[:300]))
            db.execute("INSERT INTO users(email, password_hash, role, affiliate_id, created_at) VALUES (?,?, 'affiliate', ?, ?)",
                       (email, generate_password_hash(pw), aid, now_iso()))
            audit(db, "System", "Application received", f"{name} applied to the affiliate program")
            db.commit()
            flash("Application received. Sign in any time to check its status.")
            return redirect(url_for("partner_login"))
        return render_template("apply.html", form={})

    return app


def bootstrap(app):
    """Create tables; on a brand-new database create the first admin (and optional sample data)."""
    conn = get_db()
    lock_for_setup(conn)
    init_schema(conn)
    first_run = not conn.execute("SELECT 1 FROM users LIMIT 1").fetchone()
    if first_run:
        seed.create_admin(conn, app.config["ADMIN_EMAIL"], app.config["ADMIN_PASSWORD"])
        if app.config["LOAD_SAMPLE_ON_FIRST_RUN"]:
            seed.load_sample(conn)
    conn.commit()
    if first_run:
        pw = app.config["ADMIN_PASSWORD"]
        print("\n  First run: admin login", app.config["ADMIN_EMAIL"], "/",
              pw if pw == DEFAULT_ADMIN_PASSWORD else "(the ADMIN_PASSWORD you set)")
        if app.config["LOAD_SAMPLE_ON_FIRST_RUN"]:
            print("  Sample affiliate login: rohan.mehta@example.com /", seed.SAMPLE_PASSWORD)
        print("  Change these passwords before real use.\n")


if __name__ == "__main__":
    create_app().run(host=os.environ.get("HOST", "127.0.0.1"), port=int(os.environ.get("PORT", 5000)),
                     debug=os.environ.get("FLASK_DEBUG") == "1")

"""DigitalRyze Affiliate Portal — Flask app.

Run:  python backend/app.py      then open http://127.0.0.1:5000
"""
import os
import re
import secrets

from flask import Flask, flash, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

import resets
import seed
import timeutil
from api import bp as api_bp
from auth import (check_csrf, csrf_token, current_user, home_url, login_url, request_portal, role_required,
                  sign_in_session, sign_out_session)
from config import DEFAULT_ADMIN_PASSWORD, FRONTEND_DIR, INSTANCE_DIR, ON_VERCEL, Config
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
    # Partners use the site root (sign in at /login); the team uses /admin (sign in at /admin/login).
    @app.get("/")
    @role_required("affiliate")
    def partner_home():
        return render_template("app.html", user=current_user())

    @app.get("/partner")
    def partner_old_home():
        """Old partner address: keep links that were already shared working."""
        return redirect(url_for("partner_home"))

    @app.get("/partner/login")
    def partner_old_login():
        return redirect(url_for("partner_login", **request.args))

    @app.get("/admin")
    @role_required("admin")
    def admin_home():
        return render_template("app.html", user=current_user())

    @app.route("/login", methods=["GET", "POST"])
    def partner_login():
        return sign_in("affiliate")

    @app.route("/admin/login", methods=["GET", "POST"])
    def admin_login():
        return sign_in("admin")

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
                    flash("This sign-in is for the DigitalRyze team. Partners sign in at the main page (/login).")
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

    # Forgotten passwords: partners at /forgot-password, the team at /admin/forgot-password.
    @app.route("/forgot-password", methods=["GET", "POST"])
    def forgot_password():
        return forgot("affiliate")

    @app.route("/admin/forgot-password", methods=["GET", "POST"])
    def admin_forgot_password():
        return forgot("admin")

    @app.route("/reset-password/<token>", methods=["GET", "POST"])
    def reset_password(token):
        return reset("affiliate", token)

    @app.route("/admin/reset-password/<token>", methods=["GET", "POST"])
    def admin_reset_password(token):
        return reset("admin", token)

    def forgot(role):
        """Ask for a reset link. The answer is the same whether or not the email has an account,
        so the form can't be used to find out who has one."""
        team = role == "admin"
        if request.method == "POST":
            email = request.form.get("email", "").strip().lower()
            db = get_db()
            row = db.execute(
                """SELECT u.id, u.email, a.name, a.status FROM users u LEFT JOIN affiliates a ON a.id = u.affiliate_id
                   WHERE u.email = ? AND u.role = ?""", (email, role)).fetchone()
            if row and row["status"] != "rejected" and resets.recent_requests(db, row["id"]) < resets.MAX_REQUESTS_PER_HOUR:
                token = resets.create(db, row["id"], "self")
                db.commit()                                   # save the link before the (slow) email
                sent = resets.send_link(row["email"], row["name"], reset_link(token, role), team)
                if sent:
                    resets.mark_emailed(db, token)
                who = f"Admin {row['email']}" if team else f"{row['name']} ({row['email']})"
                audit(db, "System", "Password reset requested",
                      f"{who} — " + ("link emailed" if sent else "waiting for an admin to send a link"))
                db.commit()
            if team:
                tail = ("If it doesn't arrive, ask another DigitalRyze admin to send you one." if resets.email_enabled() else
                        "Another DigitalRyze admin can send you the link from the admin console. If you're the only admin, "
                        "set a new password with: python backend/seed.py --set-password EMAIL NEWPASSWORD")
            else:
                tail = "If it doesn't arrive, the DigitalRyze partner team can send you one."
            flash(("If that email belongs to a team account, a password reset link is on its way. " if team else
                   "If that email belongs to a partner account, a password reset link is on its way. ")
                  + (f"It works for {resets.EMAIL_MINUTES} minutes. " if resets.email_enabled() else "") + tail)
            return redirect(login_url(role))
        return render_template("forgot.html", team=team, email_on=resets.email_enabled())

    def reset(role, token):
        db = get_db()
        found = resets.find(db, token)
        team = role == "admin"
        if not found or found["role"] != role:
            return render_template("reset.html", team=team, invalid=True), 404
        if request.method == "POST":
            pw, confirm = request.form.get("password", ""), request.form.get("confirm", "")
            if len(pw) < 8:
                flash("Choose a password of at least 8 characters.")
            elif pw != confirm:
                flash("The two passwords don't match.")
            else:
                db.execute("UPDATE users SET password_hash = ? WHERE id = ?", (generate_password_hash(pw), found["user_id"]))
                resets.close_all(db, found["user_id"])
                audit(db, f"Admin ({found['email']})" if team else found["email"], "Password reset",
                      ("Admin" if team else "Partner") + " set a new password with a reset link")
                db.commit()
                sign_out_session(role)
                flash("Your password has been changed. Sign in with your new password.")
                return redirect(login_url(role))
        return render_template("reset.html", team=team, invalid=False, email=found["email"])

    def reset_link(token, role="affiliate"):
        return url_for("admin_reset_password" if role == "admin" else "reset_password", token=token,
                       _external=True, _scheme="https" if ON_VERCEL else request.scheme)
    app.reset_link = reset_link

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

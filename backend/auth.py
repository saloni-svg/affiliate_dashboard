"""Sessions, current user, CSRF protection."""
import secrets
from functools import wraps

from flask import g, redirect, request, session, url_for

from db import get_db


# One browser can be signed in to both portals at once: the team sign-in and the partner sign-in
# are kept separately, so signing in to one never replaces the other.
ROLES = ("admin", "affiliate")


def request_portal():
    """Which portal this request belongs to: from the address (/admin…, /partner…), the X-Portal
    header the dashboard sends with API calls, or a form's "portal" field (sign out)."""
    path = request.path
    if path.startswith("/admin"):
        return "admin"
    if path in ("/", "/login") or path.startswith("/partner"):
        return "affiliate"
    p = request.headers.get("X-Portal") or request.form.get("portal")
    if p in ROLES:
        return p
    # Not tied to a portal (e.g. "/"): use whichever sign-in exists, the team first.
    uids = session.get("uids") or {}
    return next((r for r in ROLES if uids.get(r)), None)


def sign_in_session(role, uid):
    uids = dict(session.get("uids") or {})
    uids[role] = uid
    session["uids"] = uids
    session.permanent = True
    g.pop("user", None)


def sign_out_session(role):
    uids = dict(session.get("uids") or {})
    uids.pop(role, None)
    session["uids"] = uids
    g.pop("user", None)


def current_user():
    """The user signed in to this request's portal, or None. Rejected affiliates are treated as signed out."""
    if "user" in g:
        return g.user
    user = None
    role = request_portal()
    uid = (session.get("uids") or {}).get(role) if role else None
    if uid:
        row = get_db().execute(
            """SELECT u.id, u.email, u.role, u.affiliate_id, a.name, a.status
               FROM users u LEFT JOIN affiliates a ON a.id = u.affiliate_id WHERE u.id = ?""",
            (uid,),
        ).fetchone()
        if row and row["role"] == role and not (row["role"] == "affiliate" and row["status"] in (None, "rejected")):
            user = dict(row)
    g.user = user
    return user


def refresh_user():
    g.pop("user", None)
    return current_user()


def who_label(user) -> str:
    if not user:
        return "System"
    return f"Admin ({user['email']})" if user["role"] == "admin" else (user.get("name") or user["email"])


def csrf_token() -> str:
    if "csrf" not in session:
        session["csrf"] = secrets.token_urlsafe(32)
    return session["csrf"]


def check_csrf(token) -> bool:
    expected = session.get("csrf", "")
    return bool(token) and bool(expected) and secrets.compare_digest(token, expected)


# Affiliates and the DigitalRyze team have separate addresses:
#   affiliates  /         (sign in at /login)
#   team        /admin    (sign in at /admin/login)
HOME = {"affiliate": "partner_home", "admin": "admin_home"}
LOGIN = {"affiliate": "partner_login", "admin": "admin_login"}


def home_url(user) -> str:
    return url_for(HOME[user["role"]])


def login_url(role: str) -> str:
    return url_for(LOGIN.get(role, "partner_login"))


def role_required(role: str):
    """Only users signed in to this portal may open the page; others are sent to its sign-in page."""
    def deco(view):
        @wraps(view)
        def wrapper(*args, **kwargs):
            user = current_user()
            if not user or user["role"] != role:
                return redirect(url_for(LOGIN[role], next=request.path))
            return view(*args, **kwargs)
        return wrapper
    return deco

"""Sessions, current user, CSRF protection."""
import secrets
from functools import wraps

from flask import g, redirect, request, session, url_for

from db import get_db


def current_user():
    """The signed-in user as a dict, or None. Rejected affiliates are treated as signed out."""
    if "user" in g:
        return g.user
    user = None
    uid = session.get("uid")
    if uid:
        row = get_db().execute(
            """SELECT u.id, u.email, u.role, u.affiliate_id, a.name, a.status
               FROM users u LEFT JOIN affiliates a ON a.id = u.affiliate_id WHERE u.id = ?""",
            (uid,),
        ).fetchone()
        if row and not (row["role"] == "affiliate" and row["status"] in (None, "rejected")):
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
#   affiliates  /partner  (sign in at /partner/login)
#   team        /admin    (sign in at /admin/login)
HOME = {"affiliate": "partner_home", "admin": "admin_home"}
LOGIN = {"affiliate": "partner_login", "admin": "admin_login"}


def home_url(user) -> str:
    return url_for(HOME[user["role"]])


def login_url(role: str) -> str:
    return url_for(LOGIN.get(role, "partner_login"))


def role_required(role: str):
    """Only signed-in users with this role may open the page. Others are sent to sign in,
    or (if signed in with the other role) to their own dashboard."""
    def deco(view):
        @wraps(view)
        def wrapper(*args, **kwargs):
            user = current_user()
            if not user:
                return redirect(url_for(LOGIN[role], next=request.path))
            if user["role"] != role:
                return redirect(home_url(user))
            return view(*args, **kwargs)
        return wrapper
    return deco

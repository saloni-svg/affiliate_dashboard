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


def login_required(view):
    @wraps(view)
    def wrapper(*args, **kwargs):
        if not current_user():
            return redirect(url_for("login", next=request.path))
        return view(*args, **kwargs)
    return wrapper

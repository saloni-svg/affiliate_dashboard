"""Password reset links for partners and admins.

A reset link carries a random token. Only its SHA-256 hash is stored, so the database alone
can't be used to reset anyone's password. A link works once, until it expires, and setting a
new password cancels every other open link for that account.

Links reach the partner in one of two ways:
- by email, when SMTP_* settings are configured (see config.py), or
- through an admin, who creates a link in the admin console and sends it on (for a partner or another admin).
"""
import hashlib
import secrets
import smtplib
import ssl
from datetime import datetime, timedelta
from email.message import EmailMessage

import timeutil
from config import Config
from db import now_iso

EMAIL_MINUTES = 60          # self-service links (sent by email)
ADMIN_HOURS = 24            # links an admin creates and sends by hand
MAX_REQUESTS_PER_HOUR = 3   # per account, to stop the form being used to flood an inbox


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _expired(row) -> bool:
    return datetime.fromisoformat(row["expires_at"]) <= timeutil.now()


def create(conn, user_id: int, source: str, emailed: bool = False) -> str:
    """Store a new reset link for a user and return its raw token (only ever shown once)."""
    token = secrets.token_urlsafe(32)
    life = timedelta(minutes=EMAIL_MINUTES) if source == "self" else timedelta(hours=ADMIN_HOURS)
    conn.execute(
        """INSERT INTO password_resets(user_id, token_hash, source, emailed, created_at, expires_at)
           VALUES (?, ?, ?, ?, ?, ?)""",
        (user_id, _hash(token), source, 1 if emailed else 0, now_iso(), (timeutil.now() + life).isoformat(timespec="seconds")),
    )
    return token


def mark_emailed(conn, token: str):
    conn.execute("UPDATE password_resets SET emailed = 1 WHERE token_hash = ?", (_hash(token),))


def recent_requests(conn, user_id: int) -> int:
    since = (timeutil.now() - timedelta(hours=1)).isoformat(timespec="seconds")
    rows = conn.execute("SELECT created_at FROM password_resets WHERE user_id = ? AND source = 'self'", (user_id,)).fetchall()
    return sum(1 for r in rows if r["created_at"] >= since)


def find(conn, token: str):
    """The user a still-valid token belongs to, or None."""
    if not token or len(token) > 100:
        return None
    row = conn.execute(
        """SELECT r.id, r.expires_at, r.used_at, u.id AS user_id, u.email, u.role, a.status AS aff_status
           FROM password_resets r JOIN users u ON u.id = r.user_id
           LEFT JOIN affiliates a ON a.id = u.affiliate_id WHERE r.token_hash = ?""", (_hash(token),)).fetchone()
    if not row or row["used_at"] or _expired(row) or row["aff_status"] == "rejected":
        return None
    return dict(row)


def close_all(conn, user_id: int):
    """Called after a password change: every open link for this account stops working."""
    conn.execute("UPDATE password_resets SET used_at = ? WHERE user_id = ? AND used_at IS NULL", (now_iso(), user_id))


def waiting_for_admin(conn) -> list:
    """Requests (from partners or admins) that couldn't be emailed and are still open:
    an admin needs to create a link and send it on."""
    rows = conn.execute(
        """SELECT u.id AS user_id, u.email, u.role, u.affiliate_id, r.created_at, r.expires_at
           FROM password_resets r JOIN users u ON u.id = r.user_id
           WHERE r.source = 'self' AND r.emailed = 0 AND r.used_at IS NULL ORDER BY r.created_at""").fetchall()
    latest = {}
    for r in rows:
        if not _expired(r):
            latest[r["user_id"]] = {"userId": r["user_id"], "role": r["role"], "email": r["email"],
                                    "affiliateId": r["affiliate_id"], "at": r["created_at"]}
    return list(latest.values())


def answered_by_admin(conn, user_id: int):
    """An admin has sent this partner a link, so their open requests no longer need attention."""
    conn.execute("UPDATE password_resets SET used_at = ? WHERE user_id = ? AND source = 'self' AND used_at IS NULL",
                 (now_iso(), user_id))


# ------------------------------------------------------------------ email
def email_enabled() -> bool:
    return bool(Config.SMTP_HOST and Config.SMTP_FROM)


def send_link(to: str, name: str, link: str, team: bool = False, by_admin: bool = False) -> bool:
    """Email a reset link. Returns False (never raises) if email isn't set up or sending fails."""
    if not email_enabled():
        return False
    msg = EmailMessage()
    portal = "Admin Console" if team else "Partner Portal"
    msg["Subject"] = f"Reset your DigitalRyze {portal} password"
    msg["From"] = Config.SMTP_FROM
    msg["To"] = to
    msg.set_content(
        f"Hi {name or 'there'},\n\n"
        f"We received a request to reset the password for your DigitalRyze {portal} account.\n\n"
        f"Choose a new password here (the link works once, for {f"{ADMIN_HOURS} hours" if by_admin else f"{EMAIL_MINUTES} minutes"}):\n{link}\n\n"
        "If you didn't ask for this, you can ignore this email. Your password stays the same.\n\n"
        + ("DigitalRyze\n" if team else "DigitalRyze Partner Team\n")
    )
    try:
        ctx = ssl.create_default_context()
        if Config.SMTP_PORT == 465:
            server = smtplib.SMTP_SSL(Config.SMTP_HOST, Config.SMTP_PORT, context=ctx, timeout=15)
        else:
            server = smtplib.SMTP(Config.SMTP_HOST, Config.SMTP_PORT, timeout=15)
            server.starttls(context=ctx)
        with server:
            if Config.SMTP_USER:
                server.login(Config.SMTP_USER, Config.SMTP_PASSWORD)
            server.send_message(msg)
        return True
    except (OSError, smtplib.SMTPException) as e:
        print("Password reset email failed:", type(e).__name__, e)
        return False

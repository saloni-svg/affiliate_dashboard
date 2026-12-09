"""App configuration. Override any value with an environment variable."""
import os
import secrets

BASE_DIR = os.path.dirname(os.path.abspath(__file__))          # backend/
INSTANCE_DIR = os.path.join(BASE_DIR, "instance")
FRONTEND_DIR = os.path.join(os.path.dirname(BASE_DIR), "frontend")  # templates/ and static/
DEFAULT_ADMIN_PASSWORD = "ChangeMe@123"

# Vercel sets VERCEL=1. Its servers can't keep files, so everything must come from environment variables.
ON_VERCEL = bool(os.environ.get("VERCEL"))


def _secret_key() -> str:
    """Use SECRET_KEY from the environment, else a random key saved in instance/."""
    if os.environ.get("SECRET_KEY"):
        return os.environ["SECRET_KEY"]
    if ON_VERCEL:
        raise RuntimeError("Set SECRET_KEY in the Vercel project's environment variables.")
    os.makedirs(INSTANCE_DIR, exist_ok=True)
    path = os.path.join(INSTANCE_DIR, "secret_key")
    if not os.path.exists(path):
        with open(path, "w") as f:
            f.write(secrets.token_hex(32))
    with open(path) as f:
        return f.read().strip()


def _database() -> str:
    """DATABASE_URL (Postgres, e.g. Supabase) if set, else the local SQLite file."""
    url = os.environ.get("DATABASE_URL", "").strip()
    if url:
        return url
    if ON_VERCEL:
        raise RuntimeError("Set DATABASE_URL (the Supabase transaction pooler address) in the Vercel project's environment variables.")
    return os.environ.get("DATABASE", os.path.join(INSTANCE_DIR, "portal.db"))


def _admin_password() -> str:
    pw = os.environ.get("ADMIN_PASSWORD", DEFAULT_ADMIN_PASSWORD)
    if ON_VERCEL and pw == DEFAULT_ADMIN_PASSWORD:
        raise RuntimeError("Set ADMIN_PASSWORD in the Vercel project's environment variables (not the default).")
    return pw


class Config:
    SECRET_KEY = _secret_key()
    DATABASE = _database()

    # First admin login, created automatically when the database has no users.
    ADMIN_EMAIL = os.environ.get("ADMIN_EMAIL", "zafar@digitalryze.com")
    ADMIN_PASSWORD = _admin_password()

    # Load the sample program (5 affiliates, 12 clients, 6 months) on first run.
    LOAD_SAMPLE_ON_FIRST_RUN = os.environ.get("LOAD_SAMPLE", "1") == "1"

    # Email for partner password-reset links. Leave SMTP_HOST unset to skip email: requests then
    # appear in the admin console, where an admin creates the link and sends it to the partner.
    # Port 465 uses SSL; any other port (usually 587) uses STARTTLS.
    SMTP_HOST = os.environ.get("SMTP_HOST", "").strip()
    SMTP_PORT = int(os.environ.get("SMTP_PORT", "465") or 465)
    SMTP_USER = os.environ.get("SMTP_USER", "").strip()
    SMTP_PASSWORD = os.environ.get("SMTP_PASSWORD", "")
    SMTP_FROM = os.environ.get("SMTP_FROM", "").strip() or SMTP_USER

    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    # Vercel always serves over HTTPS, so secure cookies are the default there.
    SESSION_COOKIE_SECURE = os.environ.get("SESSION_COOKIE_SECURE", "1" if ON_VERCEL else "0") == "1"

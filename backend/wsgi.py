"""Entry point for production servers, e.g.:

    Vercel                                                (set in pyproject.toml)
    waitress-serve --port=8000 backend.wsgi:app           (Windows or Linux, run from the project folder)
    gunicorn -w 2 -b 0.0.0.0:8000 backend.wsgi:app        (Linux, run from the project folder)
"""
import os
import sys

# The backend modules import each other by plain name (import db, from app import ...),
# so make this folder importable even when loaded as backend.wsgi (Vercel) or from another directory.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from app import create_app  # noqa: E402

app = create_app()

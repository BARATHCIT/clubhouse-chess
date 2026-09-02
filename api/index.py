"""Vercel Python entrypoint for the existing Flask application."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import app  # noqa: E402


# Vercel discovers the WSGI application exported as `app`.
__all__ = ["app"]

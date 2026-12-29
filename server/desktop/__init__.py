"""Expense Tracker 2.0 desktop API.

The desktop API owns loopback cookie/CSRF exchange and exposes a mountable,
import-safe FastAPI app for the native client.
"""

from .app import app, create_app

__all__ = ["app", "create_app"]

"""Vercel serverless entry point: exposes the Flask app as the handler.

Vercel's Python runtime looks for a module-level WSGI object named ``app``.
The import below is the whole point of this file. A lint autofix once removed
it as "unused", which broke every deploy, so it is exported in ``__all__`` and
covered by ``tests/test_vercel_entry.py``.
"""

import sys
from pathlib import Path

# Ensure the project src directory is importable.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from polyclaw.web.app import app  # noqa: E402

__all__ = ["app"]

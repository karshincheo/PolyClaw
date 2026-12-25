"""The Vercel entry point must expose the Flask app.

A lint autofix once deleted the import in ``api/index.py`` as unused. Vercel
then found no handler in the file and failed every deploy. This test keeps
the export in place.
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
ENTRY = REPO_ROOT / "api" / "index.py"


def _load_entry():
    spec = importlib.util.spec_from_file_location("vercel_entry", ENTRY)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_entry_exposes_the_flask_app() -> None:
    from polyclaw.web.app import app as flask_app

    entry = _load_entry()

    assert entry.app is flask_app
    assert callable(entry.app.wsgi_app)


def test_vercel_config_points_at_the_entry_file() -> None:
    config = json.loads((REPO_ROOT / "vercel.json").read_text())

    for pattern in config["functions"]:
        assert (REPO_ROOT / pattern).is_file(), f"vercel.json names a missing function: {pattern}"
    destinations = {rule["destination"] for rule in config["rewrites"]}
    assert "/api/index.py" in destinations

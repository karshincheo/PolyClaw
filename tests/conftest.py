"""Shared test setup: import paths and a guard that keeps every test offline."""

from __future__ import annotations

import importlib.util
import socket
import sys
from pathlib import Path
from types import ModuleType

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "src"))
sys.path.insert(0, str(REPO_ROOT))


def _load_no_network() -> ModuleType:
    spec = importlib.util.spec_from_file_location("no_network", REPO_ROOT / "scripts" / "no_network.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


no_network = _load_no_network()


@pytest.fixture(autouse=True)
def _block_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """No test may touch the network.

    Uses the same guard as ``scripts/no_network.py``. A test that needs API
    data must fake ``PolymarketPublicClient._get_json`` instead.
    """
    for name in no_network.SOCKET_METHODS:
        monkeypatch.setattr(socket.socket, name, no_network.refuse)
    for name in no_network.SOCKET_FUNCTIONS:
        monkeypatch.setattr(socket, name, no_network.refuse)


@pytest.fixture
def network_blocked_error() -> type[Exception]:
    return no_network.NetworkBlockedError

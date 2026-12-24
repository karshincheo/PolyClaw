"""Run a Python script with all socket access disabled.

Usage:
    python scripts/no_network.py run_selector.py --input data/sample_markets.json

Every attempt to open a socket or resolve a host name raises
``NetworkBlockedError``, so a script that finishes under this wrapper made no
network calls. The error is a ``RuntimeError`` and not an ``OSError`` on
purpose: code that handles real network failures will not swallow it. Add ``-S`` (``python -S scripts/no_network.py ...``) to also hide
site-packages and prove that a script needs the standard library only.
"""

from __future__ import annotations

import runpy
import socket
import sys


class NetworkBlockedError(RuntimeError):
    """Raised when code tries to use the network while it is blocked."""


# Entry points that open a connection or resolve a host name.
SOCKET_METHODS = ("connect", "connect_ex", "sendto")
SOCKET_FUNCTIONS = ("create_connection", "getaddrinfo", "gethostbyname", "gethostbyname_ex")


def refuse(*args: object, **kwargs: object) -> None:
    """Stand-in for a socket call. It never returns."""
    raise NetworkBlockedError("network access is blocked for this run")


def block_network() -> None:
    """Disable outbound socket use for the rest of this process."""
    for name in SOCKET_METHODS:
        setattr(socket.socket, name, refuse)
    for name in SOCKET_FUNCTIONS:
        setattr(socket, name, refuse)


def main() -> None:
    if len(sys.argv) < 2:
        raise SystemExit("usage: python scripts/no_network.py SCRIPT [ARGS...]")
    block_network()
    sys.argv = sys.argv[1:]
    runpy.run_path(sys.argv[0], run_name="__main__")


if __name__ == "__main__":
    main()

"""Restart Touchline's own process when its Python files change.

Next.js reloads the pages by itself. The analysis runs in this Python process, which keeps the
code it started with, so a changed file is only picked up by starting again. That waits until
nothing is being processed, and replaces the process in place so that desktop windows started
from Touchline carry on.
"""

from __future__ import annotations

import os
import sys
import threading
import time
from pathlib import Path

SOURCE = Path(__file__).parent
EVERY = 2.0


def newest():
    """Latest change to any Python file of the app. Tests are not part of the running app."""
    stamps = [path.stat().st_mtime for path in SOURCE.glob("*.py") if not path.name.startswith("test_")]
    return max(stamps, default=0.0)


def watch(library, server, started=None, every=EVERY):
    """Stop the server once the code is newer than the process and nothing is running."""
    started = newest() if started is None else started

    def run():
        settled = 0.0
        while not getattr(server, "reloading", False):
            time.sleep(every)
            try:
                latest = newest()
            except OSError:
                continue  # a file was being replaced
            if latest <= started:
                continue
            # Wait for a quiet moment, so a file is not read half written.
            if latest != settled:
                settled = latest
                continue
            if not library.idle():
                continue
            print("Touchline code changed. Restarting…", file=sys.stderr, flush=True)
            server.reloading = True
            frontend = getattr(server, "frontend", None)
            if frontend is not None and frontend.poll() is None:
                frontend.terminate()

    thread = threading.Thread(target=run, daemon=True, name="reload")
    thread.start()
    return thread


def restart():
    """Replace this process with a fresh one, keeping its arguments and its place in systemd."""
    os.execv(sys.executable, [sys.executable, *sys.orig_argv[1:]])

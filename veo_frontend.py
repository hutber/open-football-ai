"""Run Next's development server in front of the loopback-only analysis API."""

import os
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import webbrowser
from pathlib import Path

FRONTEND = Path(__file__).resolve().parent / "frontend"


def node_binary():
    # Nemo and user services do not normally source the user's nvm setup.
    node = shutil.which("node")
    if node:
        return Path(node)
    nvm = Path(os.getenv("NVM_DIR") or Path.home() / ".nvm")
    alias = nvm / "alias/default"
    default = alias.read_text().strip().lstrip("v") if alias.exists() else ""
    versions = (nvm / "versions/node").glob("v*/bin/node")

    def preference(path):
        version = path.parents[1].name[1:]
        return (
            bool(default) and (version + ".").startswith(default + "."),
            tuple(int(n) for n in version.split(".") if n.isdigit()),
        )

    for path in sorted(versions, key=preference, reverse=True):
        if os.access(path, os.X_OK):
            return path
    raise SystemExit("Install Node.js 20.9 or newer to run Touchline.")


def available_port(preferred):
    with socket.socket() as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind(("127.0.0.1", preferred))
        except OSError:
            sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def existing_port(lock):
    # A second Nemo launch can arrive while Next is still starting.
    for _ in range(600):
        lock.seek(0)
        value = lock.read().strip()
        if value.isdecimal():
            return int(value)
        time.sleep(0.1)
    raise SystemExit("The other Touchline window has not started yet.")


def serve(server, port, lock, target, open_tab):
    if port == 8765:
        return run_dev(server, port, lock, target, open_tab, ".next")
    # Each additional recording needs a separate Next cache and build lock.
    with tempfile.TemporaryDirectory(dir=FRONTEND, prefix=f".next-{port}-") as dist:
        return run_dev(server, port, lock, target, open_tab, Path(dist).name)


def run_dev(server, port, lock, target, open_tab, dist):
    node = node_binary()
    cli = FRONTEND / "node_modules/next/dist/bin/next"
    if not cli.exists():
        raise SystemExit(f"Install Touchline first with npm ci --prefix {FRONTEND}")
    server.frontend_port = port
    url = f"http://127.0.0.1:{port}{target}"
    env = dict(
        os.environ,
        NEXT_TELEMETRY_DISABLED="1",
        TOUCHLINE_API_PORT=str(server.server_port),
        TOUCHLINE_DIST_DIR=dist,
        PATH=str(node.parent) + os.pathsep + os.environ.get("PATH", ""),
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with subprocess.Popen(
            [node, cli, "dev", "--hostname", "127.0.0.1", "--port", str(port)], cwd=FRONTEND, env=env
        ) as proc:
            try:
                for _ in range(600):
                    if proc.poll() is not None:
                        raise SystemExit("Next.js exited before starting.")
                    try:
                        with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                            break
                    except OSError:
                        time.sleep(0.1)
                else:
                    raise SystemExit("Next.js did not start in time.")
                lock.seek(0)
                lock.truncate()
                lock.write(str(port))
                lock.flush()
                print(url, flush=True)
                if open_tab:
                    webbrowser.open(url)
                server.frontend = proc
                status = proc.wait()
                # A restart for changed code stops Next.js on purpose.
                if status and not getattr(server, "reloading", False):
                    raise SystemExit(status)
            except KeyboardInterrupt:
                pass
            finally:
                if proc.poll() is None:
                    proc.terminate()
    finally:
        server.shutdown()
        thread.join()

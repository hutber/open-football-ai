"""Exercise the GTK Escape binding without displaying a window on the desktop."""

import os
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path


class DialogTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("broadwayd"), "GTK Broadway backend unavailable")
    def test_escape_preserves_review_and_export_prompts(self):
        with tempfile.TemporaryDirectory() as directory:
            socket = Path(directory) / "review.sock"
            env = dict(
                os.environ, XDG_RUNTIME_DIR=directory, GDK_BACKEND="broadway", BROADWAY_DISPLAY=":0"
            )
            with subprocess.Popen(["broadwayd", f"--unixsocket={socket}", ":0"], env=env) as server:
                try:
                    for _ in range(100):
                        if socket.exists():
                            break
                        time.sleep(0.02)
                    self.assertTrue(socket.exists())
                    subprocess.run(
                        ["/usr/bin/python3", __file__, "--gtk"], check=True, timeout=15, env=env
                    )
                finally:
                    server.terminate()


def check_dialogs():
    from unittest.mock import patch

    import gi

    gi.require_version("Gtk", "3.0")
    gi.require_version("Gdk", "3.0")
    from gi.repository import Gdk, GLib, Gtk

    import desktop

    def press_escape(response):
        dialog = next(w for w in Gtk.Window.list_toplevels() if w.get_visible())
        Gtk.bindings_activate(dialog, Gdk.KEY_Escape, Gdk.ModifierType(0))
        # Give GTK time to dispatch the delete event before choosing an explicit button.
        GLib.timeout_add(50, dialog.response, response)
        return False

    GLib.idle_add(press_escape, 2)
    answer = desktop.match(
        None,
        dict(
            reference="/tmp/Halfway.mp4",
            cameras=[],
            highlights=True,
            kickoffs="00:02:00",
            goals="00:20:33",
            possible="00:12:16",
            first_view="Halfway.mp4",
        ),
    )
    assert answer["clips"] and answer["goals"] == "00:20:33"
    assert answer["possible"] == "00:12:16" and answer["first_view"] == "Halfway.mp4"
    GLib.idle_add(press_escape, 3)
    assert (
        desktop.conflict(None, dict(stage="highlights", target="/tmp/x.mp4", source="y.mp4")) == "skip"
    )
    GLib.idle_add(press_escape, Gtk.ResponseType.OK)
    score = desktop.review_score(
        None,
        dict(
            origin="default",
            match="Game",
            start=[0, 0],
            scorers="H",
            colours=["0022ff", "e81421"],
            preview=None,
            goals=[dict(name="Goal 01", reason="Home")],
        ),
    )
    assert score["scorers"] == "H"
    GLib.idle_add(press_escape, Gtk.ResponseType.CANCEL)
    assert desktop.highlights_style(None, dict(recursive=False)) is None
    for response, choice in [
        (Gtk.ResponseType.OK, "reuse"),
        (1, "scan"),
        (2, "review"),
        (Gtk.ResponseType.CANCEL, None),
    ]:
        GLib.idle_add(press_escape, response)
        data = dict(mode="grouped", source="/tmp/Match", count=53, goals=6, can_scan=True)
        assert desktop.PROMPTS["reuse"](None, data) == choice

    def close_window():
        next(w for w in Gtk.Window.list_toplevels() if w.get_visible()).close()
        return False

    GLib.idle_add(close_window)
    assert desktop.reference(None, dict(names=["Veo.mp4"])) is None

    with patch("desktop.subprocess.Popen") as launch, patch("desktop.threading.Thread"):
        for mode, path, flags in [
            ("file-highlights-plain", "/tmp/Veo.mp4", ["file-highlights-plain"]),
            ("highlights", "/tmp", ["--desktop", "--highlights"]),
            (
                "clips-highlights-plain",
                "/tmp",
                ["--desktop", "--highlights", "--clips-only", "--no-score-time"],
            ),
        ]:
            app = desktop.App("python", mode, path, "goals")
            assert launch.call_args.args[0][3:] == [*flags, "--edition", "goals", path]
            app.window.destroy()


if __name__ == "__main__":
    import sys

    if "--gtk" in sys.argv:
        check_dialogs()
    else:
        unittest.main()

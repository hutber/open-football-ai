import threading
import time
import unittest
from types import SimpleNamespace
from unittest import mock

import veo_reload


class Frontend:
    def __init__(self):
        self.stopped = threading.Event()

    def poll(self):
        return 0 if self.stopped.is_set() else None

    def terminate(self):
        self.stopped.set()


class Reloading(unittest.TestCase):
    def run_watch(self, stamps, idle):
        server = SimpleNamespace(frontend=Frontend())
        library = SimpleNamespace(idle=idle)
        with mock.patch.object(veo_reload, "newest", side_effect=stamps):
            veo_reload.watch(library, server, started=10.0, every=0.01)
            server.frontend.stopped.wait(1)
            time.sleep(0.05)
        return server

    def test_unchanged_code_keeps_running(self):
        server = self.run_watch(lambda: 10.0, lambda: True)
        self.assertFalse(server.frontend.stopped.is_set())

    def test_changed_code_restarts_once_the_file_has_settled(self):
        server = self.run_watch(lambda: 11.0, lambda: True)
        self.assertTrue(server.frontend.stopped.is_set())
        self.assertTrue(server.reloading)

    def test_a_running_job_holds_the_restart_back(self):
        server = self.run_watch(lambda: 11.0, lambda: False)
        self.assertFalse(server.frontend.stopped.is_set())
        self.assertFalse(getattr(server, "reloading", False))


if __name__ == "__main__":
    unittest.main()

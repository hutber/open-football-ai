"""Tests for Process game, possession estimates and the PostgreSQL review cycle."""

import tempfile
import threading
import time
import unittest
from contextlib import ExitStack, nullcontext
from pathlib import Path
from unittest.mock import patch

import test_veo
import veo_stats
from veo_event_analysis import classify
from veo_library import Library
from veo_processing import scanned
from veo_progress import ProgressUnavailable


class StatTest(unittest.TestCase):
    def test_follow_up_needs_multiple_observations(self):
        contact = dict(dt=0, opponent=True)
        a = dict(dt=0.25, opponent=False, owner="Purple", distance=2.3)
        b = dict(a, dt=0.5)
        for observations in ([contact], [contact, a], [a, dict(b, dt=2)], [a, dict(b, owner="Red")]):
            self.assertEqual(classify(observations, "Purple")["action"], "touch")
        good = classify([contact, a, b], "Purple")
        self.assertEqual((good["action"], good["duel"]), ("pass_complete", "won"))
        miss = classify([contact, a, b], "Red")
        self.assertEqual(
            (miss["action"], miss["duel"], miss["possession_lost"]), ("pass_missed", "lost", True)
        )
        lost = classify([dict(a, distance=0.2), dict(b, distance=0.3)], "Red")
        self.assertEqual(
            (lost["action"], lost["duel"], lost["possession_lost"]), ("touch", "unknown", True)
        )

    def test_distinct_counts_and_empty_accuracy(self):
        self.assertIsNone(veo_stats.totals([])["accuracy"])
        e = dict(
            verdict="confirmed", action="assist", duel="unknown", body_part="left", possession_lost=False
        )
        stats = veo_stats.summary(
            [
                e,
                dict(e, action="pass_missed", possession_lost=True, body_part="right"),
                dict(e, body_part="head", action="goal", duel="won"),
                dict(e, verdict="pending"),
                dict(e, verdict="excluded"),
            ]
        )
        total = stats["totals"]
        self.assertEqual([total[k] for k in ("touches", "passes", "accuracy", "pending")], [3, 2, 50, 1])
        for k in (
            "shots",
            "goals",
            "assists",
            "headers",
            "headers_won",
            "won",
            "left",
            "right",
            "losses",
        ):
            self.assertEqual(total[k], 1, k)
        self.assertEqual(stats["estimates"]["touches"], 4)
        self.assertEqual(stats["estimates"]["accuracy"], 67)

    def test_scan_cache(self):
        self.assertFalse(scanned({}))
        self.assertFalse(scanned(dict(sightings=[], touch_scan="started")))
        self.assertTrue(scanned(dict(sightings=[])))
        self.assertTrue(scanned(dict(sightings=[dict(index="x", checked=True)])))
        self.assertFalse(scanned(dict(sightings=[dict(index="x")])))


class ProcessTest(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        try:
            self.db = stack.enter_context(veo_stats.connection())
        except ProgressUnavailable:
            self.skipTest("Requires local PostgreSQL")
        if not self.db.execute("SELECT to_regclass('public.player_processing')").fetchone()[0]:
            self.skipTest("Run touchline.sql first")
        self.db.execute("SET LOCAL search_path TO pg_temp")
        for table in ("player_processing", "player_events"):
            self.db.execute(f"CREATE TEMP TABLE {table} (LIKE public.{table} INCLUDING ALL)")
        stack.enter_context(patch("veo_stats.connection", return_value=nullcontext(self.db)))
        tmp = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        stack.enter_context(
            patch.dict(
                "os.environ", XDG_CACHE_HOME=str(tmp / "cache"), XDG_STATE_HOME=str(tmp / "state")
            )
        )
        movie = test_veo.VeoTest.sample_match(tmp)
        g = self.game = Library(tmp).game(movie.name)
        with patch("veo_pitch.wide_detections", return_value=([], [])):
            g.analyse()
        self.a = g.add_player(dict(name="CB", number="6"))
        self.b = g.add_player(dict(name="CF", number="6"))
        for uid in (self.a, self.b):
            g.profiles.records[uid].update(kit="Purple", views=[dict(id="view")])
        self.options = [
            dict(id=self.a, stats=True, highlights=True),
            dict(id=self.b, stats=False, highlights=False),
        ]
        self.key = dict(key=g.key, id=self.a, t=7)

    def wait(self):
        limit = time.monotonic() + 10
        while self.game.busy and time.monotonic() < limit:
            time.sleep(0.02)
        self.assertFalse(self.game.busy)
        self.assertFalse(self.game.error, self.game.error)
        for result in self.game.jobs.results.values():
            self.assertNotEqual(result["state"], "error", result)

    def test_both_outputs_share_scan_and_preserve_reviews(self):
        g = self.game

        def scan(p):
            p["sightings"] = [dict(index="x", checked=True)]
            p["events"].append(dict(t=7, status="review", seed={}, box=[4, 5, 10, 20], ball=[7, 8, 2]))

        with (
            patch("veo_session.Session.scan_match", side_effect=scan) as search,
            patch("veo_event_analysis.estimate", return_value=dict(action="pass_complete")) as estimate,
        ):
            g.jobs.submit(self.options, True)
            self.wait()
            self.assertEqual(g.person(self.a)["outputs"], [])
            self.assertFalse(g.needs_touch_search(g.person(self.b)))
            self.assertEqual(veo_stats.report(g.key, self.b)["events"], [])
            self.assertEqual(set(g.jobs.results), {self.a})
            report = veo_stats.report(g.key, self.a)
            self.assertEqual(report["estimates"]["accuracy"], 100)
            self.assertIsNone(report["totals"]["accuracy"])
            edit = dict(
                report["events"][0],
                verdict="confirmed",
                action="goal",
                body_part="head",
                duel="won",
                pitch_x=0.1,
                pitch_y=0.7,
            )
            with self.assertRaises(ValueError):
                veo_stats.review(g.key, self.a, dict(edit, pitch_x=2))
            saved = veo_stats.review(g.key, self.a, edit)
            with self.assertRaisesRegex(ValueError, "changed"):
                veo_stats.review(g.key, self.a, edit)
            g.request("delete-touch", self.key, self.a)
            self.assertEqual(veo_stats.report(g.key, self.a)["events"], [])
            g.request("restore-touch", self.key, self.a)
            g.request("review", dict(self.key, status="keep"), self.a)
            for _ in range(2):
                g.jobs.submit(self.options, True)
                self.wait()
            search.assert_called_once_with(g.person(self.a))
            estimate.assert_called_once()
            self.assertEqual(veo_stats.report(g.key, self.a), saved)
            clips, stats = self.db.execute(
                "SELECT clips,match_totals FROM player_processing WHERE player_id=%s", (self.a,)
            ).fetchone()
            self.assertEqual(len(clips["reels"]), 1)
            self.assertEqual(stats["totals"]["headers_won"], 1)
            self.assertEqual(stats["totals"]["goals"], 1)
            self.assertEqual(veo_stats.settings(g.key), g.jobs.choices)

    def test_rename_while_processing_only_updates_the_label(self):
        g = self.game
        g.profiles.records[self.a].update(variant="dark", position="CB")
        veo_stats.store_choices(g, {item["id"]: item for item in self.options})
        g.jobs.reload()
        p = g.person(self.a)
        p["events"].append(dict(t=7, status="keep", seed={}))
        veo_stats.store_clips(g.key, p)
        veo_stats.sync(g, p)
        stale = dict(p)
        old_report = veo_stats.report(g.key, self.a)
        g.message = "Checking touches"
        with patch.object(g, "busy", True), patch.object(g.jobs, "sync") as sync:
            g.request("rename", dict(self.key, name="New defender"), self.a)
            self.assertEqual(g.message, "Checking touches")
            self.assertEqual(g.active["id"], self.b)
            sync.assert_not_called()
        # A job using a snapshot from before the rename cannot overwrite the new name.
        veo_stats.store_clips(g.key, stale)
        veo_stats.sync(g, stale)
        rows = self.db.execute(
            "SELECT player_id, player_name FROM player_processing WHERE game_key=%s", (g.key,)
        )
        self.assertEqual(dict(rows), {self.a: "New defender", self.b: "CF"})
        self.assertEqual(veo_stats.report(g.key, self.a), old_report)

    def test_name_suggested_shirts_during_camera_alignment(self):
        g = self.game
        g.person(self.a)["sightings"] = []
        g.readings = [
            dict(t=2, x=60, y=30, box=[40, 10, 40, 65], kit="Purple", index=8, number="18")
        ]
        aligning, resume = threading.Event(), threading.Event()

        def align(*args):
            aligning.set()
            resume.wait(10)

        with (
            patch.object(g, "match_result", return_value=None),
            patch("veo_angles.needs_sound", return_value=True),
            patch("veo_angles.align_by_sound", side_effect=align),
            patch("veo_shirts.number_at", return_value=None),
        ):
            g.jobs.submit(self.options, False)
            try:
                self.assertTrue(aligning.wait(5))
                self.assertTrue(g.busy)
                uid = g.add_player(dict(index=8, name="New player", number="18"))
                self.assertEqual(g.active["id"], self.b)
                self.assertEqual(g.profiles.get(g.person(uid))["number"], "18")
                self.assertNotIn(uid, g.jobs.choices)
                self.assertEqual(set(g.jobs.results), {self.a})
                with self.assertRaisesRegex(ValueError, "already belongs"):
                    g.add_player(dict(index=8, name="Duplicate", number="18"))
                with self.assertRaisesRegex(ValueError, "Wait for processing"):
                    g.set_player_removed(self.a, removed=True)
            finally:
                resume.set()
                self.wait()
        self.assertEqual(g.jobs.results[self.a]["state"], "done")
        self.assertEqual(g.person(uid)["events"], [])
        reopened = Library(g.path.parent).game(g.path.name)
        self.assertEqual(reopened.person(uid)["name"], "New player")
        self.assertEqual(len(reopened.profiles.get(reopened.person(uid))["views"]), 1)

    def test_selection_validation_and_cancel_while_queued(self):
        g = self.game
        for items in (
            self.options[:1],
            self.options * 2,
            [dict(self.options[0], stats=1), self.options[1]],
        ):
            with self.assertRaises(ValueError):
                g.jobs.submit(items, False)
        g.data["scan_team"] = "Red"
        with self.assertRaisesRegex(ValueError, "team"):
            g.jobs.submit(self.options, False)
        self.assertEqual(veo_stats.settings(g.key), {})
        g.data["scan_team"] = "Purple"
        with g.worker:
            g.start(g.analyse)
            g.jobs.submit(self.options, False)
            self.assertTrue(g.jobs.snapshot()["queued"])
            with self.assertRaisesRegex(ValueError, "running"):
                g.jobs.submit(self.options, False)
            g.request("stop", {})
        self.wait()
        self.assertEqual(g.jobs.results[self.a]["state"], "stopped")
        self.assertFalse(g.jobs.waiting)

    def test_queue_and_independent_outputs(self):
        g = self.game
        g.request("mark", self.key, self.a)
        g.request("mark", dict(self.key, id=self.b), self.b)
        self.options[0]["highlights"] = False
        self.options[1]["highlights"] = True
        for p in g.data["players"]:
            p["sightings"] = []
        with g.worker:
            g.start(g.analyse)
            g.jobs.submit(self.options, False)
        self.wait()
        self.assertEqual(veo_stats.report(g.key, self.a)["estimates"]["touches"], 1)
        self.assertFalse(veo_stats.report(g.key, self.b)["events"])
        clips = dict(self.db.execute("SELECT player_id,clips FROM player_processing"))
        self.assertIsNone(clips[self.a])
        self.assertEqual(len(clips[self.b]["events"]), 1)
        g.jobs.submit([dict(item, stats=False, highlights=False) for item in self.options], False)
        self.assertFalse(g.busy)
        self.assertEqual(veo_stats.report(g.key, self.a)["estimates"]["touches"], 1)

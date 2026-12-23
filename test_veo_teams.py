"""Opening checkpoint, team filtering and reusable analysis for Touchline."""

import json
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

import veo_lineup
import veo_pitch
import veo_shirts
from veo_library import Library


class TeamTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        env = patch.dict("os.environ", XDG_CACHE_HOME=tmp.name, XDG_STATE_HOME=tmp.name)
        env.start()
        self.addCleanup(env.stop)

    def match(self):
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                "color=red:s=160x90:r=1:d=311",
                "-c:v",
                "libx264",
                "-g",
                "10",
                str(self.root / "test.mp4"),
            ],
            check=True,
        )
        return Library(self.root).game("test.mp4")

    def wait(self, game):
        limit = time.monotonic() + 5
        while game.busy and time.monotonic() < limit:
            time.sleep(0.01)
        self.assertFalse(game.busy)
        self.assertFalse(game.error, game.error)

    def test_checkpoint_waits_for_a_choice_even_after_reload(self):
        game = self.match()
        with self.assertRaises(ValueError):
            game.choose_team("Red", None)
        with patch("veo_pitch.wide_detections", return_value=([(12, 0, 40, 80, 0.95)], [])) as detect:
            game.begin()
            self.wait(game)
            self.assertEqual(detect.call_count, 30)
            self.assertEqual(game.sample_seconds, 290)
            self.assertEqual(set(game.overview()["team_examples"]), {"Red"})
            self.assertTrue(game.worker.acquire(blocking=False))
            game.worker.release()
            game = Library(self.root).game("test.mp4")
            game.begin()
            self.assertFalse(game.busy)
            self.assertTrue(game.overview()["needs_team"])
            self.assertIsNone(game.overview()["team"])
            self.assertEqual(game.parts(), [0, 0, 0, 0])
            self.assertEqual(detect.call_count, 30)
        with self.assertRaises(ValueError):
            game.choose_team("unknown", None)
        game.begin(playback_only=True)
        self.wait(game)
        uid = game.add_player({"name": "Player"})
        with self.assertRaisesRegex(ValueError, "Choose a team"):
            game.request("scan", {"key": game.key, "id": uid}, uid)
        self.assertFalse(game.index.exists())
        self.assertTrue(game.overview()["needs_team"])

    def test_single_team_switch_preserves_shirts_and_reviews(self):
        game = self.match()
        with patch("veo_pitch.wide_detections", return_value=([], [])):
            game.analyse()
        self.assertEqual(game.examples, {})
        self.assertTrue(game.overview()["needs_team"])

        def shirts(image, team):
            k = veo_shirts.KITS.index(team)
            yield (30, 32, k, 12, 10), np.full((32, 36, 3), k, np.uint8)

        def recognise(rows, images):
            return [(i, 6, 1.0, 0.1) for i in range(len(rows))]

        with (
            patch("veo_shirts.shirts", side_effect=shirts) as index,
            patch("veo_pitch.wide_detections", return_value=([(10, 10, 40, 70, 0.9)], [])) as pitch,
            patch("veo_lineup.recognise", side_effect=recognise) as ocr,
        ):
            game.choose_team("Red", None)
            self.wait(game)
            self.assertTrue(game.summary()["complete"])
            self.assertEqual(veo_shirts.indexed_team(game.index), "Red")
            self.assertTrue(all(call.args[1] == "Red" for call in index.call_args_list))
            self.assertTrue(all((call.args[0][:, 3] == 1).all() for call in ocr.call_args_list))
            self.assertEqual([r["kit"] for r in game.starting("Red", 0)], ["Red"])
            with self.assertRaises(ValueError):
                game.starting("Purple", 0)
            uid = game.add_player({"name": "Red 6"})
            game.person(uid)["kit"] = "Red"
            game.request("mark", {"key": game.key, "id": uid, "t": 21}, uid)
            old = game.patches().copy()
            before = pitch.call_count
            game = Library(self.root).game("test.mp4")
            self.assertEqual(game.overview()["team"], "Red")
            with self.assertRaises(ValueError):
                game.choose_team("Both", None)
            index.reset_mock()
            ocr.reset_mock()
            game.choose_team("Purple", "Red")
            self.wait(game)
            self.assertEqual(veo_shirts.indexed_team(game.index), "Both")
            self.assertTrue(all(call.args[1] == "Purple" for call in index.call_args_list))
            self.assertTrue(all((call.args[0][:, 3] == 0).all() for call in ocr.call_args_list))
            self.assertEqual([r["kit"] for r in game.numbers], ["Purple"])
            self.assertEqual(pitch.call_count, before)
            np.testing.assert_array_equal(game.patches()[: len(old)], old)
            self.assertTrue(game.snapshot(uid)["scan_warning"])
            self.assertEqual(game.person(uid)["events"][0]["status"], "keep")
            game.choose_team("Both", "Purple")
            self.wait(game)
            self.assertEqual([r["kit"] for r in game.numbers], ["Purple", "Red"])
            self.assertEqual(pitch.call_count, before)
            self.assertFalse(game.snapshot(uid)["scan_warning"])
            game.choose_team("Red", "Both")
            self.assertFalse(game.busy)
            self.assertEqual([r["kit"] for r in game.numbers], ["Red"])

    def test_cached_two_team_kickoff_survives_a_team_change(self):
        game = self.match()
        game.duration = 5400
        np.savez(game.index, rows=[], imgs=[])
        readings = [
            dict(t=t, kit=kit, number=str(n), quality=1.0, box=[0, 0, 10, 20], index=n)
            for kit, times in (("Red", (301, 361, 1081, 1141)), ("Purple", (1081, 1141)))
            for t in times
            for n in range(1, 6)
        ]
        game.catalogue.write_text(json.dumps(readings))
        game.data["scan_team"] = "Red"
        game.load_numbers()
        self.assertEqual(game.opening, 18)
        self.assertEqual({r["kit"] for r in game.numbers}, {"Red"})

    def test_exclude_opposition_before_comparing_player_features(self):
        colours = [(125, 32, 88), (0, 0, 200), (90, 90, 90)]
        data = dict(
            rows=np.array([(i, 20, 30, 42, 84, 0.95) for i in range(3)]),
            images=np.stack([np.full((80, 40, 3), bgr, np.uint8) for bgr in colours]),
            balls=[],
        )
        with patch("veo_pitch.similarities", return_value=[1, 1]) as compare:
            result = veo_pitch.rank_block(data, None, {}, [], "Purple")
            self.assertEqual([r["t"] for r in result], [0, 2])
            self.assertEqual(len(compare.call_args.args[0]), 2)
        readings = [
            dict(t=t, kit="Red", number=str(n), quality=1.0) for t in (301, 361) for n in range(1, 6)
        ]
        self.assertEqual(veo_lineup.opening_minute(readings, 5400, "Red"), 5)
        self.assertEqual(veo_lineup.opening_minute(readings, 5400), 0)

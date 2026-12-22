import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import av
import numpy as np

import batch
import highlights as h
import match_angles as ma
import scoreline as sc
import shirt_colours
from collision import Cancelled, Conflicts
from football_fixture import moving_ball


class ScorelineTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        env = patch.dict(os.environ, XDG_STATE_HOME=work.name)
        env.start()
        self.addCleanup(env.stop)
        self.video = self.root / "Camera.mp4"
        self.video.touch()
        self.groups = [
            ("Goal 01 - 1H 03m25s", [h.Angle(self.video, 1, True), h.Angle(self.video, 1)]),
            ("Goal 02 - 2H 08m44s", [h.Angle(self.video, 1.5, True, (0.5, 2.5))]),
        ]
        self.ui = batch.Desktop()
        self.ui.progress = Mock()
        self.replace = Conflicts(lambda *_: "replace")

    def test_starting_score_and_validation(self):
        score = sc.Scoreline("HAA", start=(0, 1))
        self.assertEqual([score.at(i) for i in range(4)], [(0, 1), (1, 1), (1, 2), (1, 3)])
        with self.assertRaises(ValueError):
            score.validate_count(2)
        with self.assertRaises(ValueError):
            sc.Scoreline("X")
        with self.assertRaises(ValueError):
            sc.Scoreline("H", colours=("FF0000,negate", "000000"))
        with self.assertRaises(ValueError):
            sc.Scoreline("H", start=(-1, 0))

    def test_choices_match_the_exact_goals_only(self):
        path = sc.state_file(self.root, self.groups)
        score = sc.Scoreline("HA", ("221B4B", "D58722"), (3, 2))
        sc.save(path, score)
        self.assertEqual(sc.load(path, 2), score)
        self.assertIsNone(sc.load(path, 1))
        self.assertNotEqual(path, sc.state_file(self.root, self.groups[::-1]))
        self.video.write_bytes(b"new recording")
        self.assertNotEqual(path, sc.state_file(self.root, self.groups))
        path.write_text("broken json")
        self.assertIsNone(sc.load(path, 2))

    def test_skip_score_or_cancel_keeps_existing_highlights(self):
        target = self.root / "Highlights.mp4"
        target.write_bytes(b"keep")
        self.ui.ask = Mock(side_effect=[{"enabled": False}, None])
        with patch.object(shirt_colours, "suggest", return_value=(None, None)):
            self.assertIsNone(sc.review(self.groups, self.video, self.root, None, self.ui))
            self.assertEqual(self.ui.ask.call_args.kwargs["origin"], "default")
            with patch("goal_visibility.view_reason", return_value=None), self.assertRaises(Cancelled):
                h.build_in(self.root, self.groups, "best", self.ui, self.replace, self.video)
        self.assertEqual(target.read_bytes(), b"keep")
        self.assertFalse(sc.state_file(self.root, self.groups).exists())
        self.assertFalse(list(self.root.glob(".highlights-*")))
        self.assertNotIn("HOME", h.badge("Goal 01", 1, 0))

    def test_unusable_colours_and_missing_frames(self):
        self.assertIsNone(shirt_colours.pair([(50, 100, 180)] * 6))
        self.assertEqual(shirt_colours.suggest(self.groups, self.root), (None, None))

    def test_cli_checks_scorers_against_match(self):
        folder = self.root / "Clips/Goals/Goal 01"
        folder.mkdir(parents=True)
        (folder / "Wide.mp4").touch()
        for options in (
            ["--scorers", "HA"],
            ["--shirts", "001122", "334455"],
            ["--scorers", "H", "--recursive"],
            ["--scorers", "H", "--no-score-time"],
        ):
            args = ma.parser().parse_args([str(self.root), "--highlights", *options])
            with patch("goal_visibility.view_reason", return_value=None), self.assertRaises(ValueError):
                ma.run(args, ma.Console())

    def test_badges_only_appear_with_score_or_time(self):
        for name, clock in [
            ("Goal 01 - Recording 00-03-50.3", r"00\:03\:50"),
            ("Goal 01 - 1H 03m25s", r"1H  03\:25"),
        ]:
            self.assertIn(clock, h.badge(name, 1, 0, sc.Scoreline("H")))
            self.assertIn("GOAL 01", h.badge(name, 1, 0))
            self.assertIn("REPLAY 1", h.badge(name, 1, 1, sc.Scoreline("H")))
            for event in (name, name.replace("Goal", "Play")):
                for replay in (0, 1, 2):
                    self.assertEqual(h.badge(event, 1, replay, show_time=False), "")
                    self.assertEqual(h.badge(event, 1, replay, sc.Scoreline("H"), show_time=False), "")

    def test_rendered_score_changes_on_marker_and_stays_on_replay(self):
        # Two strips of each colour against a green background.
        field = "color=c=0x367F38:s=640x360:r=25:d=3"
        for x, y, colour in [
            (64, 110, "E53644"),
            (248, 180, "E53644"),
            (330, 90, "226BEC"),
            (478, 177, "226BEC"),
        ]:
            field += f",drawbox=x={x}:y={y}:w=20:h=62:c=0x{colour}:t=fill"
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-y",
                "-f",
                "lavfi",
                "-i",
                field + moving_ball(25),
                "-threads",
                "2",
                "-c:v",
                "libx264",
                "-g",
                "25",
                self.video,
            ],
            check=True,
        )

        def answer(kind, **data):
            self.assertEqual(kind, "scoreline")
            self.assertEqual(data["origin"], "suggested")
            self.assertTrue(Path(data["preview"]).is_file())
            self.assertEqual(len(data["goals"]), 2)
            self.assertEqual(data["start"], (0, 0))
            blue, red = sorted(data["colours"])
            np.testing.assert_allclose(list(bytes.fromhex(blue)), [34, 107, 236], atol=6)
            np.testing.assert_allclose(list(bytes.fromhex(red)), [229, 54, 68], atol=6)
            return dict(enabled=True, colours=[red, blue], scorers="HA", start=[0, 0])

        self.ui.ask = Mock(side_effect=answer)
        stats = h.build_in(self.root, self.groups, "all", self.ui, self.replace, self.video)
        self.assertEqual(stats["Replays"], 1)
        self.ui.ask.assert_called_once()
        self.assertFalse(Path(self.ui.ask.call_args.kwargs["preview"]).exists())
        self.assertEqual(sc.load(sc.state_file(self.root, self.groups), 2).at(2), (1, 1))

        digits = {}
        with av.open(str(self.root / "Highlights.mp4")) as movie:
            for n, frame in enumerate(movie.decode(video=0)):
                if n in (0, 29, 30, 90, 179, 180, 209, 210, 239):
                    rgb = frame.to_ndarray(format="rgb24")
                    digits[n] = rgb[50:108, 162:280].astype(float)
                    np.testing.assert_allclose(rgb[75, 61], [229, 54, 68], atol=12)
                    np.testing.assert_allclose(rgb[75, 381], [34, 107, 236], atol=12)

        def difference(a, b):
            return np.abs(digits[a] - digits[b]).mean()

        # 0-0 before 1s, then 1-0 for the rest of goal 1, the replay and
        # the lead-in to goal 2. Its marker is 1s into a trimmed source window.
        self.assertLess(difference(0, 29), 2)
        self.assertGreater(difference(29, 30), 4)
        for frame in (90, 179, 180, 209):
            self.assertLess(difference(30, frame), 2)
        self.assertGreater(difference(209, 210), 4)
        self.assertGreater(difference(0, 210), 4)
        self.assertLess(difference(210, 239), 2)

        scored = self.root / "Highlights.mp4"
        original = scored.stat()
        self.ui.ask.reset_mock()
        with (
            patch("goal_direction.analyse", side_effect=AssertionError("Reanalysed saved score")),
            patch.object(sc, "review", side_effect=AssertionError("Reviewed score")),
            patch.object(sc, "save", side_effect=AssertionError("Changed score")),
        ):
            h.build_in(
                self.root, self.groups, "all", self.ui, self.replace, self.video, score_time=False
            )
        self.ui.ask.assert_not_called()
        self.assertEqual(scored.stat().st_mtime_ns, original.st_mtime_ns)
        with av.open(str(self.root / h.filename(False))) as movie:
            sampled = []
            for index, frame in enumerate(movie.decode(video=0)):
                if index in (0, 90, 180):
                    # The whole badge area must remain the original pitch, including on replays.
                    corner = frame.to_ndarray(format="rgb24")[50:108, 54:744].astype(float)
                    self.assertLess(np.abs(corner - [54, 127, 56]).max(), 8)
                    sampled.append(index)
            self.assertEqual(sampled, [0, 90, 180])

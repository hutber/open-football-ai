import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import numpy as np

import goal_direction as gd
import goal_visibility as visibility
import highlights
import scoreline


class DirectionTests(unittest.TestCase):
    def tracks(self, xs, first=-1.8):
        return [gd.Sample(first + i * 0.4, [], (x, 0.57)) for i, x in enumerate(xs)]

    def test_opposite_ends_and_second_half(self):
        right = self.tracks([0.4, 0.58, 0.7, 0.85])
        left = self.tracks([0.7, 0.62, 0.41, 0.19])
        plays = [
            ("Goal 01 - 1H 05m11s", right),
            ("Goal 02 - 1H 11m59s", left),
            ("Goal 03 - 2H 04m17s", right),
            ("Goal 04 - 2H 09m30s", left),
        ]
        _, scorers, reasons = gd.predictions(plays, None)
        self.assertEqual(scorers, "HAAH")
        self.assertEqual(reasons, ["Ball →", "Ball ←", "Ball →", "Ball ←"])

    def test_earlier_pass_cannot_decide_the_score(self):
        trace = self.tracks([0.17, 0.35, 0.59, 0.84], -10)
        self.assertEqual(gd.direction(trace), (0, "Unclear"))
        self.assertEqual(gd.direction(trace + self.tracks([0.67, 0.51, 0.33, 0.12])), (-1, "Ball"))

    def test_fixed_camera_with_keeper_needs_visible_ball_motion(self):
        field = np.full((180, 320), 100, np.uint8)
        early = [(s, field) for s in self.tracks([0.17, 0.35, 0.59, 0.84], -10)]
        frames = []
        for i in range(8):
            keeper = [(0.25 + i * 0.003, None)]
            image = field.copy()
            image[35:65, 78 + i : 85 + i] = 215
            frames.append((gd.Sample(-1 + i / 4, keeper, None), image))
        self.assertFalse(visibility.visible(early + frames))
        for sample, image in frames:
            sample.ball = (0.5, 0.5)
            image[88:93, 158:163] = 245
        self.assertFalse(visibility.visible(frames))
        sample, image = frames[4]
        sample.ball = (0.3, 0.5)
        image[88:93, 94:99] = 245
        self.assertTrue(visibility.visible(frames))

    def test_player_only_evidence_requires_distant_sustained_play(self):
        samples = []
        for i in range(4):
            players = [(x + i * 0.035, None) for x in (0.2, 0.5, 0.7)]
            image = np.zeros((180, 320), np.uint8)
            for x, _ in players:
                image[108:125, int(x * 320) : int(x * 320) + 6] = 200
            samples.append((gd.Sample(-0.5 + i / 4, players, None, player_height=0.08), image))
        self.assertTrue(visibility.visible(samples))
        for sample, _ in samples:
            sample.player_height = 0.2
        self.assertFalse(visibility.visible(samples))

    def test_stationary_ball_and_pan_cannot_award_goal(self):
        trace = self.tracks([0.44, 0.51, 0.6, 0.68])
        for sample in trace:
            sample.drift = sample.ball[0] - 0.44
        self.assertEqual(gd.direction(trace), (0, "Unclear"))
        image = np.random.default_rng(15).normal(size=(100, 320)).astype(np.float32)
        self.assertAlmostEqual(gd.background_motion(image, np.roll(image, 16, axis=1)), 0.05, places=2)
        self.assertEqual(gd.predictions([("Goal 01", [])], None)[1], "?")

    def test_shirt_order_and_players_moving_towards_left(self):
        blue = [20, 60, 230]
        orange = [230, 125, 20]
        trace = [
            gd.Sample(
                -2.4 + i * 0.4,
                [(x - 0.2, orange), (x - 0.1, orange), (x + 0.1, blue), (x + 0.2, blue)],
                None,
            )
            for i, x in enumerate([0.76, 0.67, 0.55, 0.43, 0.30])
        ]
        colours, scorers, reasons = gd.predictions([("Goal 01", trace)], ("143CE6", "E67D14"))
        self.assertEqual(colours, ("E67D14", "143CE6"))
        self.assertEqual(scorers, "A")
        self.assertEqual(reasons, ["Players ←"])
        for sample in trace:
            sample.time -= 5
        self.assertEqual(gd.direction(trace), (0, "Unclear"))
        for sample in trace:
            sample.time += 5
            sample.players = sample.players[:1]
        self.assertEqual(gd.direction(trace), (0, "Unclear"))

    def test_no_replay_votes_and_saved_corrections_take_priority(self):
        fake = highlights.Angle(Path("sample.mp4"), 12, True)
        groups = [("Goal 01", [fake, highlights.Angle(Path("replay.mp4"), 8)])]
        ui = Mock()
        ui.ask.return_value = {
            "enabled": True,
            "colours": ["FF0000", "0000FF"],
            "start": [0, 0],
            "scorers": "A",
        }
        image = np.zeros((90, 160, 3), np.uint8)
        trace = self.tracks([0.4, 0.5, 0.8])
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(gd, "frames", return_value=[(s.time, image) for s in trace]) as read,
            patch.object(gd, "observe", side_effect=trace),
            patch("shirt_colours.suggest", return_value=(None, None)),
        ):
            result = scoreline.review(groups, Path("match.mp4"), Path(tmp), None, ui)
            self.assertEqual(ui.ask.call_args.kwargs["scorers"], "H")
            self.assertEqual(result.scorers, "A")
            scoreline.review(groups, Path("match.mp4"), Path(tmp), result, ui)
            read.assert_called_once_with(fake)
            self.assertEqual(ui.ask.call_args.kwargs["scorers"], "A")

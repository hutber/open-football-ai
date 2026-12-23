"""Real local inference and exports using a synthetic pitch and non-match footage."""

import csv
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import batch
import footage
import goal_finder as gf
import goal_visibility
import highlights
import match_angles
import scoreline
import single_video
from collision import Conflicts
from football_fixture import pitch_source


class FootageTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        env = patch.dict(os.environ, XDG_CACHE_HOME=work.name, XDG_STATE_HOME=work.name)
        env.start()
        self.addCleanup(env.stop)
        self.ui = batch.Desktop()
        self.ui.send = Mock()
        self.ui.ask = Mock(side_effect=AssertionError("Unexpected prompt"))
        self.screen = "testsrc2=size=320x180:rate=25:duration=4"

    def video(self, name, content):
        path = self.root / name
        subprocess.run(
            [
                "ffmpeg",
                "-loglevel",
                "error",
                "-nostdin",
                "-f",
                "lavfi",
                "-i",
                content,
                "-threads",
                "2",
                "-c:v",
                "libx264",
                "-g",
                "250",
                "-pix_fmt",
                "yuv420p",
                path,
            ],
            check=True,
        )
        return path

    def test_checks_the_cut_including_short_replays(self):
        footage_then_pattern = (
            pitch_source(seconds=3) + "[f];testsrc2=size=320x180:rate=25:duration=10[t];"
            "[f][t]concat=n=2:v=1:a=0"
        )
        path = self.video("one recording.mp4", footage_then_pattern)
        self.assertTrue(footage.contains(path, 1, (0, 3)))
        self.assertFalse(footage.contains(path, 6, (3, 13)))
        self.assertTrue(footage.contains(path, 9))
        self.assertFalse(footage.contains(path, 9, short_replay=True))
        with patch.object(footage, "_samples", side_effect=AssertionError("Repeated decode")):
            self.assertFalse(footage.contains(path, 6, (3, 13)))

    def test_football_in_a_later_chapter(self):
        blank = self.video("first.mp4", "color=green:s=320x180:d=2")
        match = self.video("second.mp4", pitch_source(seconds=3))
        first = gf.Part(blank, blank, 2)
        second = gf.Part(match, match, 3)
        self.assertFalse(footage.in_cuts([(first, 0, 2)], 1))
        self.assertTrue(footage.in_cuts([(first, 0, 2), (second, 0, 3)], 2.5))

    def test_off_camera_finish_rejects_early_play_and_saved_score(self):
        path = self.video(
            "half pitch.mp4",
            pitch_source(seconds=3)
            + "[live];"
            + pitch_source(seconds=12, live=False)
            + "[idle];[live][idle]concat=n=2:v=1:a=0",
        )
        part = gf.Part(path, path, 15)
        groups = [("Goal 01", [highlights.Angle(path, 9, True, (0, 15))])]
        state = scoreline.state_file(self.root, groups)
        scoreline.save(state, scoreline.Scoreline("A"))
        target = self.root / "Highlights.mp4"
        target.write_bytes(b"keep")
        self.assertIsNone(goal_visibility.cut_reason([(part, 0, 15)], 9, goal=False))
        with (
            patch.object(single_video, "find_events", return_value=[(9, "Possible")]),
            patch.object(highlights, "render_shot", side_effect=AssertionError("Attempted render")),
            patch.object(scoreline, "load", side_effect=AssertionError("Applied a stale score")),
        ):
            result = single_video.run(path, True, self.ui)
            self.assertEqual(result["counts"], {goal_visibility.OFF_CAMERA: 1})
            self.assertEqual(result["exported"], 0)
            self.assertFalse((self.root / "Clips").exists())
            result = highlights.build_in(
                self.root, groups, "best", self.ui, Conflicts(lambda *_: "replace"), path
            )
            self.assertEqual(result, {goal_visibility.OFF_CAMERA: 1, "Highlights skipped": 1})
        self.ui.ask.assert_not_called()
        self.assertEqual(target.read_bytes(), b"keep")

    def test_split_cuts_and_replay_promotion_use_only_the_finish(self):
        idle = self.video("quiet.mp4", pitch_source(seconds=5, live=False))
        live = self.video("active.mp4", pitch_source(seconds=5))
        cuts = [(gf.Part(live, live, 5), 0, 5), (gf.Part(idle, idle, 5), 0, 5)]
        self.assertIsNone(goal_visibility.cut_reason(cuts, 5.1))
        self.assertEqual(goal_visibility.cut_reason(cuts, 8), goal_visibility.OFF_CAMERA)
        rejected = highlights.Angle(idle, 3, True, (0, 5))
        accepted = highlights.Angle(live, 3)
        groups = [("Goal 01", [rejected, accepted, rejected])]
        kept, counts = highlights.football_groups(groups, "all", self.ui)
        self.assertEqual(kept, [("Goal 01", [accepted])])
        self.assertEqual(counts, {goal_visibility.OFF_CAMERA: 2})

    def test_no_footage_skips_score_and_preserves_existing_highlights(self):
        other = self.video("football match.mp4", self.screen)
        target = self.root / "Highlights.mp4"
        target.write_bytes(b"keep")
        with patch.object(highlights, "render_shot", side_effect=AssertionError("Unexpected render")):
            result = highlights.build_in(
                self.root,
                [("Goal 01", [highlights.Angle(other, 2)])],
                "best",
                self.ui,
                Conflicts(lambda *_: "replace"),
                other,
            )
        self.assertEqual(result, {footage.SKIPPED: 1, "Highlights skipped": 1})
        self.ui.ask.assert_not_called()
        self.assertEqual(target.read_bytes(), b"keep")
        self.assertFalse(list(self.root.glob(".highlights-*")))

    def test_existing_groups_lose_empty_goal_and_promote_valid_replay(self):
        other = self.video("wide.mp4", self.screen)
        match = self.video("net.mp4", pitch_source(seconds=3))
        reject = highlights.Angle(other, 2, True)
        keep = highlights.Angle(match, 1)
        groups = [("Goal 01", [reject]), ("Goal 02", [reject, keep, reject])]
        self.ui.ask.side_effect = None
        self.ui.ask.return_value = {
            "enabled": True,
            "colours": ["0000AA", "AA0000"],
            "start": [0, 0],
            "scorers": "H",
        }
        with patch.object(highlights, "render_shot", wraps=highlights.render_shot) as render:
            stats = highlights.build_in(
                self.root, groups, "best", self.ui, Conflicts(self.fail), self.root / "Goals"
            )
        self.ui.ask.assert_called_once()
        self.assertEqual(self.ui.ask.call_args.args[0], "scoreline")
        self.assertEqual([g["path"] for g in self.ui.ask.call_args.kwargs["goals"]], [str(match)])
        self.assertEqual(stats[footage.SKIPPED], 3)
        self.assertEqual(stats["Goals in highlights"], 1)
        self.assertEqual(stats["Replays"], 0)
        render.assert_called_once()
        self.assertEqual(render.call_args.args[0], keep)
        self.assertEqual(render.call_args.args[2:4], (1, 0))
        self.assertAlmostEqual(gf.probe(self.root / "Highlights.mp4")[0], 3, delta=0.1)

    def test_grouping_marks_filtered_view_and_writes_only_the_game(self):
        other = self.video("wide.mp4", self.screen)
        match = self.video("side.mp4", pitch_source(seconds=4))
        before = [gf.fingerprint(p) for p in [other, match]]
        args = match_angles.parser().parse_args(
            [str(self.root), "--reference", "wide.mp4", "--anchor", "side.mp4@2=2", "--goal", "2"]
        )
        result = match_angles.run(args, Mock())
        self.assertEqual(result["errors"], [])
        self.assertEqual(result["exported"], 1)
        self.assertEqual(result["counts"][footage.SKIPPED], 1)
        clips = self.root / "Clips"
        with (clips / "Goal markers.csv").open(encoding="utf-8-sig") as f:
            rows = {r["File"]: r for r in csv.DictReader(f)}
        self.assertEqual(rows["wide.mp4"]["Status"], footage.SKIPPED)
        self.assertEqual(rows["wide.mp4"]["Clip"], "")
        self.assertEqual(rows["side.mp4"]["Status"], "Exported")
        self.assertEqual(list(clips.rglob("*.mp4")), [clips / rows["side.mp4"]["Clip"]])
        self.assertEqual([gf.fingerprint(p) for p in [other, match]], before)

    def test_run_here_and_single_recording_skip_without_collection(self):
        path = self.video("match.mp4", self.screen)
        (self.root / "decisions.csv").write_text("timeline,seconds,status\n1,2,Goal\n")
        self.ui.ask.side_effect = ["reuse"]
        with (
            patch.object(gf, "scan_part", return_value=[]),
            patch.object(gf, "write_goal", side_effect=AssertionError("Unexpected export")),
        ):
            result = batch.run(self.root, True, self.ui)
            self.assertEqual(result["counts"], {footage.SKIPPED: 1})
            self.assertEqual(result["exported"], 0)
            last = [c for c in self.ui.send.call_args_list if c.args[0] == "scan_status"][-1]
            self.assertEqual(last.kwargs["state"], "skipped")
            self.assertEqual(last.kwargs["detail"], footage.SKIPPED)
            self.assertEqual(self.ui.ask.call_args.args, ("reuse",))
            with patch.object(single_video, "review", return_value=([(2, "Goal")], True)):
                for make_highlights in (True, False):
                    result = single_video.run(path, make_highlights, self.ui)
                    self.assertEqual(result["counts"][footage.SKIPPED], 1)
                    self.assertEqual(result["exported"], 0)
        self.assertEqual(list(self.root.rglob("*.mp4")), [path])

    def test_standalone_review_keeps_original_link_but_makes_no_movie(self):
        path = self.video("example.mp4", self.screen)
        part = gf.Part(path, path, 4)
        args = gf.parser().parse_args([str(path), "--clips", "hd"])
        row = dict(status="Goal", seconds=2)
        with patch.object(gf, "encode_clip", side_effect=AssertionError("Unexpected render")):
            event = gf.render(row, [[part]], args)
            self.assertEqual(event["views"][0]["src"], path.as_uri())
            self.assertIsNone(gf.reel(self.root, [event]))

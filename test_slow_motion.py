"""Exercise mixed camera clocks, silent goal detection and the actual cuts."""

import csv
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import cv2
import numpy as np

import batch
import footage
import goal_finder as gf
import goal_visibility
import highlights
import match_angles as ma
import recordings
import single_video
import slow_motion
from football_fixture import pitch_source
from synchronization import Span


class SlowMotionTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        env = patch.dict(os.environ, XDG_CACHE_HOME=work.name, XDG_STATE_HOME=work.name)
        env.start()
        self.addCleanup(env.stop)

    def part(self, name, **kwargs):
        source = self.root / name
        return gf.Part(source, source, 120, **kwargs)

    def test_rate_is_not_a_slow_motion_flag(self):
        self.assertAlmostEqual(gf.rate("60000/1001"), 59.94, places=2)
        for raw in ["0/0", "bad", None, "-30", "inf"]:
            self.assertIsNone(gf.rate(raw))
        for name in ["Slow_Mo_12.22.2026_12.54.01_merged.mp4", "Slo-Mo/1.mp4", "Slow motion.mov"]:
            self.assertTrue(self.part(name, fps=50).slow_motion)
        for fps in [25, 29.97, 50, 59.94, 120]:
            self.assertFalse(self.part("Slow Movers/side.mp4", fps=fps).slow_motion)
        meta = {
            "format": {"tags": {"com.android.capture.fps": "100"}},
            "streams": [{"codec_type": "video", "duration": "40", "avg_frame_rate": "50/1"}],
        }
        path = self.root / "renamed.mp4"
        path.touch()
        with patch.object(gf.sp, "check_output", return_value=json.dumps(meta)):
            part = gf.describe(path, False)
        self.assertEqual((part.fps, part.capture_fps), (50, 100))
        self.assertTrue(part.slow_motion)

    def test_tight_only_for_goals_and_respects_explicit_durations(self):
        slow = self.part("Slow_Mo.mp4")
        normal = self.part("match.mp4", fps=50)
        args = gf.parser().parse_args([])
        self.assertEqual(gf.clip_window([normal], 27, args), ([(normal, 18, 15)], 9))
        self.assertEqual(gf.clip_window([slow], 27, args), ([(slow, 23.5, 5)], 3.5))
        for category in ("Goals", "Goal candidates"):
            event = batch.Moment(category, 27)
            self.assertEqual(gf.clip_window([slow], 27, event), ([(slow, 23.5, 5)], 3.5))
        action = batch.Moment("Action", 27, 5, 4)
        self.assertEqual(gf.clip_window([slow], 27, action), ([(slow, 22, 9)], 5))
        args = gf.parser().parse_args(["--after", "3"])
        self.assertEqual(gf.clip_window([slow], 1, args), ([(slow, 0, 4)], 1))
        args = gf.parser().parse_args(["--before", "9", "--after", "6"])
        self.assertEqual(gf.clip_window([slow], 27, args), ([(slow, 18, 15)], 9))

    def test_chapter_boundary_and_matched_range(self):
        one = self.part("slow_mo/first.mp4")
        two = self.part("slow_mo/second.mp4", start=120)
        cuts, marker = gf.clip_window([one, two], 121, batch.Moment("Goals", 121))
        self.assertEqual(cuts, [(one, 117.5, 2.5), (two, 0, 2.5)])
        self.assertEqual(marker, 3.5)
        camera = ma.Camera(one, "one")
        span = Span(50, 60, 0, 10)
        cuts, marker = recordings.clip_window(camera, span, 51, {})
        self.assertEqual((cuts, marker), ([(one, 50, 2.5)], 1))
        cuts, marker = recordings.clip_window(camera, span, 59, {})
        self.assertEqual((cuts, marker), ([(one, 55.5, 4.5)], 3.5))

    def test_loud_reaction_does_not_move_the_finish(self):
        shot = dict(time=46.28, score=14, cues={"ball flight": 14})
        reaction = dict(
            time=49,
            score=20,
            cues={"frame shake": 1, "local movement": 2, "audio rise": 10, "impact sound": 1},
        )
        self.assertEqual(
            batch.moments([reaction, shot], [], None),
            [batch.Moment("Goal candidates", 46.28)],
        )

    def test_manual_two_point_sync_and_single_offset(self):
        main = ma.Camera(self.part("wide.mp4", fps=29.97), "main")
        side = ma.Camera(self.part("side.mp4", fps=50), "side")
        ma.manual_timings([main, side], {"side.mp4": "10=20, 01:30=01:00"})
        self.assertEqual(side.to_reference(70), 50)
        span, local = side.locate(50)
        self.assertEqual(local, 70)
        self.assertIsNone(side.locate(75)[1])
        self.assertEqual(recordings.clip_window(side, span, local, {})[0][0][1:], (66.5, 5))
        for bad in ("1=2,1=5", "1=2,3=2", "8=10,2=12", "1=1,2=3,5=6", "1=3,2=120"):
            with self.assertRaises(ValueError):
                ma.manual_timings([main, side], {"side.mp4": bad})
        self.assertEqual(side.locate(50)[1], 70)
        ma.manual_timings([main, side], {"side.mp4": "10=20"})
        self.assertEqual(side.locate(50)[1], 40)
        self.assertFalse(side.slow_motion)

    def test_reuse_previous_markers_and_short_replays(self):
        clip = self.root / "Goals/Goal 01/renamed.mp4"
        clip.parent.mkdir(parents=True)
        clip.touch()
        row = {
            "Group": "Goal 01",
            "File": "slow_mo.mov",
            "Reference": "wide.mov",
            "Reference time": "50",
            "File time": "90",
            "In clip": "9",
            "Status": "Exported",
            "Clip": str(clip.relative_to(self.root)),
        }
        angle = highlights.from_markers(self.root, [row])[0][1][0]
        with patch.object(gf, "probe", return_value=(15, False)):
            self.assertIs(highlights.timed_view(angle, True, "full"), angle)
            self.assertEqual(highlights.timed_view(angle, False, "best").window, (5.5, 10.5))
            replay = highlights.timed_view(angle, True, "all")
            self.assertEqual(footage.shot_window(15, 9, replay.window, True), (6.5, 10, 9))
            self.assertEqual(footage.shot_window(15, 9, None, True), (5.5, 11.5, 9))
        with patch.object(gf, "probe", return_value=(5, False)):
            self.assertEqual(highlights.timed_view(angle, False, "full").marker, 3.5)
            self.assertEqual(highlights.timed_view(angle, True, "best").window, (1, 4.5))

    def test_keeping_an_older_export_keeps_its_lead_in(self):
        part = self.part("Slow_Mo.mp4")
        camera = ma.Camera(part, "Slow_Mo", [Span(0, 120, 0, 120)])
        with (
            patch.object(goal_visibility, "cut_reason", return_value=None),
            patch.object(gf, "write_goal", return_value=False),
            patch.object(gf, "probe", return_value=(15, False)),
        ):
            ma.export(self.root, [camera], [], [(20, "Goal")], Mock(), ma.Conflicts(lambda *_: "skip"))
        with (self.root / "Clips/Goal markers.csv").open(encoding="utf-8-sig") as f:
            row = next(csv.DictReader(f))
        self.assertEqual(row["Status"], "Skipped")
        self.assertEqual(gf.elapsed(row["In clip"]), 9)

    def silent_video(self, name, *, cross=False):
        path = self.root / name
        frames = np.full((250, 270, 480), 90, np.uint8)
        for i, frame in enumerate(frames):
            cv2.polylines(
                frame, [np.array([(230, 148), (230, 88), (390, 88), (390, 148)])], False, 230, 2
            )
            x = round(140 + (i / 50 - 2) * 200)
            cv2.circle(frame, (x if cross else min(x, 340), 120), 3, 235, -1)
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-f",
                "rawvideo",
                "-s",
                "480x270",
                "-pix_fmt",
                "gray",
                "-r",
                "50",
                "-i",
                "-",
                "-c:v",
                "libx264",
                "-g",
                "25",
                "-bf",
                "0",
                "-threads",
                "2",
                "-pix_fmt",
                "yuv420p",
                str(path),
            ],
            input=frames.tobytes(),
            check=True,
        )
        return gf.describe(path)

    def test_ball_flight_and_cross_with_real_decoding(self):
        part = self.silent_video("Slow_Mo_test.mp4")
        self.assertEqual(part.fps, 50)
        options = batch.scan_options()
        with patch.object(gf, "features", side_effect=AssertionError("Unnecessary full scan")):
            hits = gf.scan_part(part, options)
            self.assertEqual(len(hits), 1)
            self.assertAlmostEqual(hits[0]["time"], 3, delta=0.1)
            self.assertEqual(batch.classify(hits[0]), "Goal candidates")
            with patch.object(slow_motion, "scan", side_effect=AssertionError("Cache miss")):
                self.assertEqual(single_video.find_events(part, Mock()), [(hits[0]["time"], "Possible")])
        with (
            patch.object(footage, "in_cuts", return_value=True),
            patch.object(goal_visibility, "visible", return_value=False),
        ):
            self.assertIsNone(goal_visibility.cut_reason([(part, 0, 5)], 3))
        cross = self.silent_video("Slow_Mo_cross.mp4", cross=True)
        self.assertEqual(slow_motion.scan(cross.source, cross.duration), [])

    def test_grouped_goal_and_slow_replay_share_the_finish(self):
        for filename, rate in (("wide.mp4", 25), ("Slow_Mo.mp4", 50)):
            subprocess.run(
                [
                    "ffmpeg",
                    "-v",
                    "error",
                    "-f",
                    "lavfi",
                    "-i",
                    pitch_source(rate=rate, seconds=22),
                    "-c:v",
                    "libx264",
                    "-threads",
                    "2",
                    "-bf",
                    "0",
                    "-g",
                    "25",
                    str(self.root / filename),
                ],
                check=True,
            )
        args = ma.parser().parse_args(
            [
                str(self.root),
                "--reference",
                "wide.mp4",
                "--anchor",
                "Slow_Mo.mp4@0=2,20=12",
                "--goal",
                "10",
                "--highlights",
                "--no-score-time",
            ]
        )
        result = ma.run(args, Mock())
        self.assertEqual(result["errors"], [])
        output = self.root / "Clips"
        with (output / "Goal markers.csv").open() as report:
            rows = {row["File"]: row for row in csv.DictReader(report)}
        for filename, time, marker, length in (("wide.mp4", 10, 9, 15), ("Slow_Mo.mp4", 16, 3.5, 5)):
            row = rows[filename]
            self.assertEqual(gf.elapsed(row["File time"]), time)
            self.assertEqual(gf.elapsed(row["In clip"]), marker)
            self.assertAlmostEqual(gf.probe(output / row["Clip"])[0], length, places=2)
        video = self.root / highlights.filename(False)
        self.assertAlmostEqual(gf.probe(video)[0], 18.5, places=2)
        (goal,) = json.loads(video.with_suffix(".score.json").read_text())["goals"]
        self.assertEqual((goal["goal_frame"], goal["replay_frames"]), (270, [450]))

    def test_single_file_export_and_score_timing(self):
        source = self.root / "Slow_Mo.mp4"
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                pitch_source(rate=50, seconds=12),
                "-c:v",
                "libx264",
                "-threads",
                "2",
                "-bf",
                "0",
                "-g",
                "25",
                str(source),
            ],
            check=True,
        )
        ui = Mock()
        ui.ask.return_value = dict(events=[["00:00:06.42", True]], extra="")
        with patch.object(single_video, "find_events", return_value=[(6.42, "Possible")]):
            single_video.run(source, False, ui)
        self.assertEqual(ui.ask.call_args.kwargs["events"][0][0], "00:00:06.42")
        output = self.root / "Clips" / source.name
        (goal,) = (output / "Goals").glob("*.mp4")
        self.assertEqual(gf.describe(goal, False).fps, 50)
        self.assertAlmostEqual(gf.probe(goal)[0], 5, places=2)
        ui.ask.return_value = "reuse"
        single_video.run(source, True, ui, score_time=False)
        video = self.root / f"{source.name} - {highlights.filename(False)}"
        self.assertAlmostEqual(gf.probe(video)[0], 5, places=2)
        timeline = json.loads(video.with_suffix(".score.json").read_text())["goals"]
        self.assertEqual((timeline[0]["goal_frame"], timeline[0]["end_frame"]), (105, 150))

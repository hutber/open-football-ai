import csv
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import numpy as np

import batch
import goal_finder as gf
import match_angles as ma
import recordings
import synchronization as sync
from football_fixture import pitch_source


class RecordingTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        env = patch.dict(os.environ, XDG_CACHE_HOME=work.name, XDG_STATE_HOME=work.name)
        env.start()
        self.addCleanup(env.stop)
        self.ui = Mock()

    def make_camera(self, name, duration, sound=False):
        path = self.root / name
        path.touch()
        return ma.Camera(gf.Part(path, path, duration, key=name, has_audio=sound), path.stem)

    def args(self, *extra):
        return ma.parser().parse_args([str(self.root), "--desktop", "--by-recording", *extra])

    def test_labelled_clip_needs_unique_audio_and_ignores_filename_clock(self):
        camera = self.make_camera("main.mp4", 180, True)
        folder = self.root / "Highlights"
        folder.mkdir()
        clip = folder / "24 - 01-18-10 Goal.mp4"
        clip.touch()
        (folder / "25 00-01-00 - Save.mp4").touch()
        (folder / "26 00-02-00 - Goal.mp4").symlink_to(clip)
        rng = np.random.default_rng(103)
        powers = rng.lognormal(4, 2, size=(8400, 126)).astype("f")
        excerpt = powers[2450:3150]
        full = sync.fingerprint(powers, dense=True)
        part = sync.fingerprint(excerpt, dense=True)
        self.assertIsNone(sync.Reference(full).match(part))
        self.assertIsNone(sync.Reference(np.vstack([full, full])).match(part, labelled_clip=True))
        self.assertIsNone(sync.Reference(full).match(np.zeros_like(part), labelled_clip=True))
        with (
            patch.object(recordings, "sound_features", return_value=full),
            patch.object(gf, "probe", return_value=(15, True)) as probe,
            patch.object(sync, "audio", return_value=excerpt),
        ):
            events = recordings.labelled_goals(self.root, camera, self.root, self.ui.progress)
        probe.assert_called_once_with(clip)
        ((name, t, status),) = events
        self.assertEqual((name, status), ("main.mp4", "Goal"))
        self.assertAlmostEqual(t, 2800 * 256 / 12000, delta=0.2)

    def test_old_highlights_recheck_saves_and_respect_later_corrections(self):
        camera = self.make_camera("main.mp4", 180, True)
        state = batch.saved_review([[camera.source]]).with_suffix(".match.json")
        state.parent.mkdir()
        state.write_text(
            json.dumps({"recordings": [["main.mp4", 25, "Goal"], ["main.mp4", 55, "Goal"]]})
        )
        self.ui.ask.side_effect = ["best", "reuse", None, "best", "reuse", None]
        with (
            patch.object(ma, "cameras", return_value=[camera]),
            patch.object(
                recordings, "labelled_goals", return_value=[("main.mp4", 56, "Goal")]
            ) as labels,
        ):
            with self.assertRaises(ma.Cancelled):
                ma.run(self.args("--highlights"), self.ui)
            self.assertEqual(
                self.ui.ask.call_args.kwargs["events"],
                [["main.mp4", "00:00:25.0", False], ["main.mp4", "00:00:56.0", True]],
            )
            state.write_text(
                json.dumps({"recordings": [["main.mp4", 25, "Goal"]], "reviewed_goals": True})
            )
            with self.assertRaises(ma.Cancelled):
                ma.run(self.args("--highlights"), self.ui)
            self.assertEqual(self.ui.ask.call_args.kwargs["events"], [["main.mp4", "00:00:25.0", True]])
            labels.assert_called_once()

    def test_plain_highlights_list_includes_progress_and_saved_times(self):
        first = self.make_camera("A.mp4", 10)
        second = self.make_camera("B.mp4", 10)
        (self.root / "A.lrv").touch()
        state = batch.saved_review([[second.source]]).with_suffix(".single.json")
        state.parent.mkdir()
        state.write_text("[]")
        self.ui.ask.side_effect = ["best", None]
        frames = bytes(gf.H * gf.W * 40)
        with (
            patch.object(ma, "cameras", return_value=[second, first]),
            patch.object(gf, "probe", return_value=(10, False)),
            patch.object(gf, "chunks", return_value=[frames, frames, frames[: len(frames) // 2]]),
            patch.object(batch, "time") as timer,
            self.assertRaises(ma.Cancelled),
        ):
            timer.monotonic.side_effect = [0, 1, 2, 3]
            ma.run(self.args("--highlights", "--no-score-time"), self.ui)
        queue, *updates = self.ui.send.call_args_list
        self.assertEqual(queue.args, ("scan_queue",))
        self.assertEqual(queue.kwargs["paths"], [str(first.source), str(second.source)])
        states = [c.kwargs for c in updates if c.args[0] == "scan_status"]
        self.assertEqual([s["percent"] for s in states if s["percent"]], [40, 80, 99])
        self.assertEqual(
            [s["path"] for s in states if s["state"] == "done"],
            [str(first.source), str(second.source)],
        )
        self.assertIn("saved", states[-1]["detail"])

    def test_independent_times_and_cancel(self):
        a = self.make_camera("net.mov", 120)
        b = self.make_camera("silent.mp4", 80)
        self.ui.ask.return_value = None
        peak = {"time": 19.0, "score": 10, "cues": {"net deflection": 10}}
        with (
            patch.object(ma, "cameras", return_value=[a, b]),
            patch.object(gf, "scan_part", return_value=[peak]) as scan,
            patch.object(ma, "align", side_effect=AssertionError("Unexpected midfield scan")),
            self.assertRaises(ma.Cancelled),
        ):
            ma.run(self.args(), self.ui)
        self.assertEqual([call.args[0] for call in scan.call_args_list], [a.part, b.part])
        self.assertEqual(self.ui.ask.call_count, 1)
        self.assertEqual(self.ui.ask.call_args.args, ("recordings",))
        self.assertEqual(
            self.ui.ask.call_args.kwargs["events"],
            [["net.mov", "00:00:19.0", False], ["silent.mp4", "00:00:19.0", False]],
        )
        self.assertFalse((self.root / "Clips").exists())
        self.assertFalse(list(self.root.rglob("*.match.json")))

    def test_local_time_validation_and_saved_individual_goal(self):
        camera = self.make_camera("short.mov", 18)
        state = batch.saved_review([[camera.source]]).with_suffix(".single.json")
        state.parent.mkdir()
        state.write_text(json.dumps([[10, "Goal"]]))
        self.ui.ask.side_effect = [
            "best",
            "reuse",
            dict(events=[["short.mov", "19", True]], clips=True),
            None,
        ]
        with (
            patch.object(ma, "cameras", return_value=[camera]),
            patch.object(gf, "scan_part", side_effect=AssertionError("Lost file review")),
            self.assertRaises(ma.Cancelled),
        ):
            ma.run(self.args("--highlights"), self.ui)
        _, _, first, second = self.ui.ask.call_args_list
        self.assertEqual(first.kwargs["events"], [["short.mov", "00:00:10.0", True]])
        self.assertIn("outside short.mov", second.kwargs["error"])

    def test_audio_links_multiple_sets_and_retains_uncovered_events(self):
        a = self.make_camera("A.mov", 140, True)
        b = self.make_camera("B.mov", 60, True)
        c = self.make_camera("C.mov", 100, True)
        d = self.make_camera("D.mov", 50, True)
        e = self.make_camera("E.mov", 40)
        cameras = [a, b, c, d, e]
        groups = [[cam.source] for cam in cameras]
        rng = np.random.default_rng(334)
        one = rng.normal(size=(round(140 / sync.DT), 36)).astype("f")
        two = rng.normal(size=(round(100 / sync.DT), 36)).astype("f")
        samples = {
            "A": one,
            "B": one[180 : 180 + round(60 / sync.DT)],
            "C": two,
            "D": two[120 : 120 + round(50 / sync.DT)],
        }
        with patch.object(
            recordings, "sound_features", side_effect=lambda cam, *_: samples[cam.label]
        ) as read:
            sets = recordings.match_recordings(cameras, self.root, Mock())
        self.assertEqual(read.call_count, 4)
        self.assertEqual([[v.label for v in views] for views in sets], [["A", "B"], ["C", "D"], ["E"]])
        events = [
            ("A.mov", 47, "Possible"),
            ("B.mov", 20, "Goal"),
            ("C.mov", 47, "Goal"),
            ("D.mov", 29, "Possible"),
            ("E.mov", 32, "Goal"),
        ]
        plays = recordings.grouped_events(groups, sets, events, ma.group_events)
        self.assertEqual(len(plays), 3)
        self.assertEqual([len(group) for group, _, _ in plays], [2, 2, 1])
        self.assertTrue(all(status == "Goal" for _, _, status in plays))
        self.assertAlmostEqual(plays[0][1], 20 + 180 * sync.DT, delta=0.1)
        sets[0][1].spans = [sync.Span(0, 30, 25, 55)]
        [(views, local, status)] = recordings.grouped_events(
            groups, sets, [("B.mov", 50, "Goal")], ma.group_events
        )
        self.assertEqual((views[0].label, len(views), local, status), ("B", 1, 50, "Goal"))

    def test_consecutive_chapters_merge_boundary_hits_without_mixing_other_takes(self):
        angles = [
            self.make_camera(name, 20)
            for name in ("FILE1387.MOV", "FILE1388.MOV", "FI011388.MOV", "FI031388.MOV")
        ]
        groups = gf.discover(self.root, self.root / "Goal Review")
        self.assertEqual(
            [[p.name for p in g] for g in groups],
            [["FILE1387.MOV"], ["FILE1388.MOV", "FI011388.MOV"], ["FI031388.MOV"]],
        )
        sets = recordings.match_recordings(angles, self.root, Mock())
        plays = recordings.grouped_events(
            groups,
            sets,
            [
                ("FILE1387.MOV", 19, "Goal"),
                ("FILE1388.MOV", 19, "Possible"),
                ("FI011388.MOV", 1, "Goal"),
                ("FI031388.MOV", 1, "Goal"),
            ],
            ma.group_events,
        )
        self.assertEqual(len(plays), 3)
        views, t, status = plays[1]
        self.assertEqual((views[0].label, t, status), ("FI011388", 1, "Goal"))
        cuts, mark = recordings.clip_window(
            views[0], views[0].spans[0], t, recordings.chapter_tracks(groups, angles)
        )
        self.assertEqual(mark, 9)
        self.assertEqual(
            [(p.source.name, s, d) for p, s, d in cuts],
            [("FILE1388.MOV", 12, 8), ("FI011388.MOV", 0, 7)],
        )

    def test_saved_shared_clock_can_switch_to_recording_review(self):
        camera = self.make_camera("partial.mov", 42)
        state = batch.saved_review([[camera.source]]).with_suffix(".match.json")
        state.parent.mkdir()
        state.write_text(json.dumps(dict(reference="partial.mov", events=[[15, "Goal"]])))
        self.ui.ask.side_effect = ["reuse", dict(recordings=True), None]
        with (
            patch.object(ma, "cameras", return_value=[camera]),
            patch.object(gf, "scan_part", return_value=[]),
            self.assertRaises(ma.Cancelled),
        ):
            ma.run(ma.parser().parse_args([str(self.root), "--desktop"]), self.ui)
        self.assertEqual(
            [c.args[0] for c in self.ui.ask.call_args_list], ["reuse", "match", "recordings"]
        )
        self.assertEqual(self.ui.ask.call_args.kwargs["events"], [["partial.mov", "00:00:15.0", True]])
        self.assertEqual(json.loads(state.read_text())["reference"], "partial.mov")

    def test_real_chapter_exports_and_highlights_in_recording_order(self):
        for name, color in [("FILE1388.MOV", "green"), ("FI011388.MOV", "blue")]:
            subprocess.run(
                [
                    "ffmpeg",
                    "-v",
                    "error",
                    "-nostdin",
                    "-f",
                    "lavfi",
                    "-i",
                    pitch_source("160x90", 10, color, 26),
                    "-g",
                    "10",
                    "-c:v",
                    "libx264",
                    self.root / name,
                ],
                check=True,
            )
        self.ui.ask.side_effect = [
            "best",
            dict(
                events=[
                    ["FI011388.MOV", "2", True],
                    ["FI011388.MOV", "19", False],
                    ["FILE1388.MOV", "13", True],
                ],
                clips=True,
            ),
        ]
        result = ma.run(self.args("--highlights"), self.ui)
        self.assertEqual(result["errors"], [])
        updates = [c.kwargs for c in self.ui.send.call_args_list if c.args[0] == "scan_status"]
        rendered = [s["path"] for s in updates if s["state"] == "rendering"]
        self.assertEqual(
            rendered, [str(self.root / p) for p in ("FILE1388.MOV", "FI011388.MOV", "FI011388.MOV")]
        )
        self.assertEqual(updates[-1]["state"], "done")
        self.assertEqual(result["exported"], 5)
        self.assertEqual(result["counts"]["Goals in highlights"], 2)
        self.assertEqual(result["counts"]["Other plays"], 1)
        self.assertEqual(result["counts"]["Highlights videos"], 2)
        self.assertEqual(result["location"], str(self.root))
        self.assertFalse(list((self.root / "Clips").glob("Highlights*")))
        self.assertEqual([c.args[0] for c in self.ui.ask.call_args_list], ["style", "recordings"])
        clips = self.root / "Clips"
        with (clips / "Goal markers.csv").open(encoding="utf-8-sig") as stream:
            markers = list(csv.DictReader(stream))
        self.assertEqual([r["File"] for r in markers], ["FILE1388.MOV", "FI011388.MOV", "FI011388.MOV"])
        self.assertEqual([r["File time"] for r in markers], ["00:00:13.0", "00:00:02.0", "00:00:19.0"])
        self.assertEqual(markers[1]["In clip"], "00:00:09.0")
        self.assertAlmostEqual(gf.probe(clips / markers[1]["Clip"])[0], 15, delta=0.15)
        info = json.loads(
            subprocess.check_output(
                [
                    "ffprobe",
                    "-v",
                    "error",
                    "-of",
                    "json",
                    "-show_entries",
                    "chapter_tags=title",
                    self.root / "Highlights - Extended.mp4",
                ]
            )
        )
        self.assertEqual(
            [c["tags"]["title"] for c in info["chapters"]],
            [
                "Goal 01 - Recording 00-00-13.0",
                "Goal 02 - Recording 00-00-02.0",
                "Play 01 - Recording 00-00-19.0",
            ],
        )
        self.assertAlmostEqual(gf.probe(self.root / "Highlights - Goals only.mp4")[0], 30, delta=0.15)
        self.ui.ask.side_effect = ["reuse", None]
        with (
            patch.object(gf, "scan_part", side_effect=AssertionError("Rescanned")),
            self.assertRaises(ma.Cancelled),
        ):
            ma.run(self.args(), self.ui)
        self.assertEqual(self.ui.ask.call_args.kwargs["events"][1], ["FI011388.MOV", "00:00:02.0", True])

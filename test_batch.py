import csv
import errno
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import numpy as np

import batch
import collection
import goal_finder as gf
from closeups import FaceSamples, intervals
from collision import Cancelled, Conflicts
from folders import video_folders
from football_fixture import pitch_source


class Desktop:
    def __init__(self, replies=()):
        self.prompts = []
        self.messages = []
        self.replies = iter(replies)

    def send(self, kind, **kwargs):
        self.messages.append(dict(kind=kind, **kwargs))

    def progress(self, *a):
        pass

    def ask(self, kind, **data):
        self.prompts.append((kind, data))
        reply = next(self.replies)
        if reply == "accept":
            return [row[1:4] for row in data["groups"]]
        return reply


class BatchTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "Football"
        self.week = self.root / "Mayfield/1011/Weeks/Week 14"
        self.away = self.root / "Winchmore_Hill/2022/Week_9_3_2_Cup_Away"
        self.week.mkdir(parents=True)
        self.away.mkdir(parents=True)
        env = patch.dict(os.environ, XDG_CACHE_HOME=tmp.name, XDG_STATE_HOME=tmp.name)
        env.start()
        self.addCleanup(env.stop)

    def clip(self, folder):
        path = folder / "Clips/Action/Action 01 - 00-00-01.0.mp4"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"test")
        part = gf.Part(folder / "recording.mov", folder / "recording.mov", 8.0)
        return collection.Export.record(path, [(part, 0.25, 4)], "Action", folder)

    def test_path_examples(self):
        self.assertEqual(
            collection.context(self.week, self.week / "0000.mts"), ("Mayfield", "1011", "Week 14")
        )
        self.assertEqual(
            collection.context(self.away, self.away / "test.mp4"),
            ("Winchmore_Hill", "2022", "Week_9_3_2_Cup_Away"),
        )
        season = self.root / "Mayfield/1011"
        self.assertEqual(
            collection.context(season, season / "Home Cup.mp4"), ("Mayfield", "1011", "Home Cup")
        )
        self.assertEqual(
            collection.context(Path("/media/Match A"), Path("a.mov")),
            ("Unknown club", "Unknown season", "Match A"),
        )

    def test_only_video_folders_and_never_recurse_into_outputs(self):
        for f in ["x.mts", "Clips/x.mp4", "clips/y.mov", "Goal Review/previews/z.mp4", ".hidden/a.mp4"]:
            p = self.week / f
            p.parent.mkdir(exist_ok=True, parents=True)
            p.touch()
        (self.away / "linked").symlink_to(self.week, target_is_directory=True)
        self.assertEqual(list(video_folders(self.root, False)), [])
        self.assertEqual(list(video_folders(self.root, True)), [str(self.week)])
        self.assertEqual(list(video_folders(self.week, False)), [str(self.week)])
        self.assertEqual(
            gf.discover(self.week, self.week / "Goal Review", recursive=False), [[self.week / "x.mts"]]
        )

    def test_confirm_per_file_and_remember_all(self):
        first = self.clip(self.week)
        ask = Mock(side_effect=["replace", "skip", "replace-all"])
        policy = Conflicts(ask)
        self.assertEqual(
            [policy.allow("input", first.path)[0] for i in range(5)], [True, False, True, True, True]
        )
        self.assertEqual(ask.call_count, 3)
        skip = Conflicts(Mock(return_value="skip-all"))
        self.assertFalse(skip.allow("input", first.path)[0])
        self.assertTrue(skip.allow("input", self.root / "new.mp4")[0])
        with self.assertRaises(Cancelled):
            Conflicts(Mock(return_value="cancel")).allow("input", first.path)

    def test_bad_encode_preserves_old_file(self):
        clip = self.clip(self.week)
        original = clip.sources[0][0]
        original.touch()
        part = gf.Part(original, original, 6)
        with patch.object(gf.sp, "run", side_effect=OSError("interrupted")):
            with self.assertRaises(OSError):
                gf.write_goal([(part, 0, 4)], clip.path, Conflicts(lambda *_: "replace"))
        self.assertEqual(clip.path.read_bytes(), b"test")

    def test_goal_candidates_can_be_spliced_after_a_cut_between_keyframes(self):
        source = self.week / "camera.mp4"
        subprocess.run(
            [
                "ffmpeg", "-v", "error", "-nostdin", "-f", "lavfi", "-i",
                "testsrc2=s=320x180:r=50:d=5", "-f", "lavfi", "-i", "sine=d=5:r=48000",
                "-c:v", "libx264", "-threads:v", "2", "-g", "250", "-bf", "0",
                "-c:a", "aac", source,
            ],
            check=True,
        )
        # This is the old export command. Its duration is correct, but its first
        # keyframe precedes the visible cut and is marked for discard.
        legacy = self.root / "old.mp4"
        subprocess.run(
            [
                "ffmpeg", "-v", "error", "-ss", "1.4", "-i", source, "-t", "1",
                "-c", "copy", "-metadata", "comment=Goal Finder test", legacy,
            ],
            check=True,
        )
        self.assertAlmostEqual(gf.probe(legacy)[0], 1, delta=0.1)
        self.assertFalse(gf.check_goal(legacy, "Goal Finder test", 1))
        # Both a clean start and a mid-GOP start from the same camera must
        # use matching decoder settings in the destination folder.
        events = [batch.Moment("Goal candidates", t, 0.5, 0.5) for t in (0.5, 1.9)]
        with (
            patch.object(gf, "scan_part", return_value=[]),
            patch.object(batch, "moments", return_value=events),
            patch("goal_visibility.cut_reason", return_value=None),
        ):
            result = batch.run(self.week, False, Desktop())
        self.assertEqual(result["errors"], [])
        self.assertEqual(result["exported"], 2)
        settings = []
        for path in sorted((self.week / "Clips/Goal candidates").glob("*.mp4")):
            info = json.loads(subprocess.check_output([
                "ffprobe", "-v", "error", "-read_intervals", "%+#32", "-show_data_hash", "sha256",
                "-show_entries", "stream=index,codec_type,width,height,time_base,extradata_hash,nb_frames:"
                "packet=stream_index,flags,pts_time", "-of", "json", path,
            ]))
            video, audio = info["streams"]
            self.assertEqual((video["width"], video["height"], video["nb_frames"]), (320, 180, "50"))
            self.assertEqual(audio["codec_type"], "audio")
            first = next(p for p in info["packets"] if p["stream_index"] == video["index"])
            self.assertIn("K", first["flags"])
            self.assertNotIn("D", first["flags"])
            self.assertAlmostEqual(float(first["pts_time"]), 0, places=3)
            settings.append([(s["time_base"], s["extradata_hash"]) for s in (video, audio)])
        self.assertEqual(len(settings), 2)
        self.assertEqual(settings[0], settings[1])
        kept, missing = sorted((self.week / "Clips/Goal candidates").glob("*.mp4"))
        before = gf.fingerprint(kept)
        missing.unlink()
        ui = Desktop(["reuse"])
        with (
            patch.object(gf, "scan_part", side_effect=AssertionError("unexpected scan")),
            patch("goal_visibility.cut_reason", return_value=None),
        ):
            result = batch.run(self.week, False, ui)
        self.assertEqual([kind for kind, _ in ui.prompts], ["reuse"])
        self.assertEqual(result["counts"], {"Reused": 1, "Goal candidates": 1})
        self.assertEqual(result["exported"], 1)
        self.assertEqual(gf.fingerprint(kept), before)
        self.assertAlmostEqual(gf.probe(missing)[0], 1, delta=0.05)
        suggestions = batch.scan_goals([[source]])
        self.assertEqual([row["status"] for row in suggestions], ["Possible", "Possible"])
        self.assertEqual([row["seconds"] for row in suggestions], [0.5, 1.9])
        source.touch()
        self.assertFalse(batch.scan_goals([[source]]))

    def test_disambiguate_games_and_sanitise(self):
        clips = [self.clip(self.week / "left"), self.clip(self.week / "right")]
        for clip in clips:
            clip.context = ("..", "//", "../game")
        targets = [p for _, p in collection.destinations(self.root, clips)]
        self.assertEqual(len(set(targets)), 2)
        for path in targets:
            self.assertTrue(path.resolve().is_relative_to(self.root / "Clips"))

    def test_collection_cross_device_and_log(self):
        clip = self.clip(self.week)
        real_replace = os.replace

        def replace(src, dst):
            if src == clip.path:
                raise OSError(errno.EXDEV, "different drives")
            return real_replace(src, dst)

        with patch("collection.os.replace", side_effect=replace):
            moved = collection.collect(self.root, [clip], Conflicts(Mock()), lambda *_: None, self.fail)
        self.assertFalse(clip.path.exists())
        self.assertEqual(moved[0].read_bytes(), b"test")
        self.assertEqual(
            moved[0].relative_to(self.root).as_posix(),
            "Clips/Mayfield/1011/Week 14/Action/Mayfield - 1011 - Week 14 - Action 01 - 00-00-01.0.mp4",
        )
        with (self.root / "Clips/origins.txt").open() as f:
            last = list(csv.DictReader(f, delimiter="\t"))[-1]
        self.assertEqual(last["Action"], "Moved")
        self.assertEqual(last["Original clip"], str(clip.path))
        self.assertEqual(last["Collected clip"], str(moved[0]))
        self.assertEqual(last["Source video"], str(clip.sources[0][0]))

    def test_changed_file_and_link_not_moved(self):
        clip = self.clip(self.week)
        clip.path.write_bytes(b"someone edited this")
        errors = []
        self.assertFalse(
            collection.collect(self.root, [clip], Conflicts(Mock()), lambda *_: None, errors.append)
        )
        self.assertTrue(errors)
        self.assertTrue(clip.path.exists())
        (self.root / "Clips/Winchmore_Hill").symlink_to(self.week, target_is_directory=True)
        other = self.clip(self.away)
        self.assertFalse(
            collection.collect(self.root, [other], Conflicts(Mock()), lambda *_: None, errors.append)
        )
        self.assertTrue(other.path.exists())

    def test_detection_types(self):
        sample = FaceSamples(gf.FPS)
        sample(np.zeros((10, 180, 320), np.uint8))
        self.assertFalse(sample.hits)
        self.assertEqual(intervals([0.2, 1, 1.2, 2.5, 2.7, 12, 12.4]), [(1, 2.7), (12, 12.4)])
        hits = [
            dict(
                time=i * 20,
                score=10,
                cues={"frame shake": s, "audio rise": a, "local movement": 5, "impact sound": 0},
            )
            for i, (s, a) in enumerate([(8, 0), (0, 4), (0, 0)])
        ]
        types = [m.category for m in batch.moments(hits, [25, 25.2], None)]
        self.assertEqual(types, ["Goal candidates", "Reactions", "Face close-ups", "Action"])
        self.assertFalse(batch.moments(hits[:1], [], [dict(seconds=0, status="Dismissed")]))

    def test_scan_queue_and_failures_are_per_source(self):
        for path in (self.week / "wide.mp4", self.away / "wide.mp4", self.week / "wide.lrv"):
            path.touch()
        self.clip(self.week)
        ui = Desktop()

        def describe(source):
            if source.parent == self.week:
                raise ValueError("Damaged file")
            return gf.Part(source, source, 8)

        with patch.object(gf, "describe", side_effect=describe), patch.object(gf, "scan_part", return_value=[]):
            result = batch.run(self.root, True, ui)
        self.assertEqual(len(result["errors"]), 1)
        self.assertEqual([m["kind"] for m in ui.messages[:2]], ["scan_queue", "scan_queue"])
        first, second = str(self.week / "wide.mp4"), str(self.away / "wide.mp4")
        self.assertEqual([p for m in ui.messages[:2] for p in m["paths"]], [first, second])
        states = [m for m in ui.messages if m["kind"] == "scan_status"]
        self.assertEqual([(m["path"], m["state"]) for m in states], [
            (first, "scanning"), (first, "failed"), (second, "scanning"), (second, "done"),
        ])
        self.assertEqual(states[1]["detail"], "Damaged file")

    def test_failed_chapter_skips_only_linked_chapters(self):
        for name in ("GH010001.mp4", "GH020001.mp4", "GH030001.mp4"):
            (self.week / name).touch()
        ui = Desktop()
        with patch.object(gf, "describe", side_effect=ValueError("Unreadable")):
            batch.run(self.week, False, ui)
        states = [m["state"] for m in ui.messages if m["kind"] == "scan_status"]
        self.assertEqual(states, ["scanning", "failed", "skipped", "skipped"])

    def test_failed_export_does_not_get_a_success_tick(self):
        video = self.week / "camera.mp4"
        video.touch()
        ui = Desktop()
        with (
            patch.object(gf, "describe", return_value=gf.Part(video, video, 30)),
            patch.object(gf, "scan_part", return_value=[]),
            patch.object(batch, "moments", return_value=[batch.Moment("Goals", 10)]),
            patch("goal_visibility.cut_reason", return_value=None),
            patch.object(gf, "write_goal", side_effect=OSError("Disk full")),
        ):
            batch.run(self.week, False, ui)
        states = [m for m in ui.messages if m["kind"] == "scan_status"]
        self.assertEqual([m["state"] for m in states], ["scanning", "exporting", "failed"])
        self.assertIn("Disk full", states[-1]["detail"])

    def test_recursive_end_to_end(self):
        for d in (self.week, self.away):
            subprocess.run(
                [
                    "ffmpeg",
                    "-nostdin",
                    "-v",
                    "error",
                    "-f",
                    "lavfi",
                    "-i",
                    pitch_source(seconds=4),
                    "-c:v",
                    "libx264",
                    "-threads",
                    "1",
                    str(d / "test.mp4"),
                ],
                check=True,
            )
            (d / "decisions.csv").write_text("timeline,seconds,status,note\n1,2,Goal,checked\n")
        self.assertEqual(batch.run(self.root, False, Desktop())["exported"], 0)
        first = Desktop(["reuse", "reuse", None])
        self.assertEqual(batch.run(self.root, True, first)["exported"], 2)
        self.assertEqual([k for k, _ in first.prompts], ["reuse", "reuse", "collect"])
        previous = self.week / "Clips/Goals/Goal 01 - 00-00-02.0.mp4"
        self.assertTrue(previous.exists())
        unrelated = self.week / "Clips/other.mp4"
        unrelated.write_bytes(b"private")
        # A matching filename alone is insufficient to reuse a clip.
        for folder in (self.week, self.away):
            (folder / "Clips/Goals" / previous.name).write_bytes(b"unrelated file")
        second = Desktop(["reuse", "skip", "reuse", "replace", "accept"])
        result = batch.run(self.root, True, second)
        self.assertFalse(result["errors"])
        self.assertEqual(result["moved"], 1)
        self.assertEqual(second.prompts[-1][1]["count"], 1)
        self.assertEqual(previous.read_bytes(), b"unrelated file")
        self.assertEqual(unrelated.read_bytes(), b"private")
        third = Desktop(["reuse", "replace-all", "reuse", "accept", "skip-all"])
        result = batch.run(self.root, True, third)
        self.assertEqual(result["moved"], 1)
        self.assertEqual(
            [p.get("stage") for _, p in third.prompts], [None, "export", None, None, "collection"]
        )
        self.assertTrue((self.away / "Clips/Goals/Goal 01 - 00-00-02.0.mp4").exists())
        self.assertTrue(all((d / "test.mp4").is_file() for d in [self.away, self.week]))


if __name__ == "__main__":
    unittest.main()

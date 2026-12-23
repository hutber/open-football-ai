import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import av
import numpy as np

import batch
import highlights
import reel_score as rs
from collision import Cancelled, Conflicts
from football_fixture import pitch_source


class ReelScoreTests(unittest.TestCase):
    def test_play_and_replay_do_not_change_score_or_shift_goals_only_markers(self):
        shots = [
            ("Play 01", "save", 45, 30, 0),
            ("Play 01", "save replay", 15, 10, 1),
            ("Goal 01", "goal", 45, 30, 0),
            ("Goal 01", "goal replay", 15, 10, 1),
            ("Play 02", "chance", 30, 15, 0),
            ("Goal 02", "finish", 45, 30, 0),
        ]
        parts, chapters, finishes = highlights.assemble(shots, True)
        self.assertEqual(parts, ["goal", "goal replay", "finish"])
        self.assertEqual(chapters, [(0, 60, "Goal 01"), (60, 105, "Goal 02")])
        self.assertEqual([g.goal_frame for g in finishes], [30, 90])
        self.assertEqual(finishes[0].replay_frames, [45])
        _, _, events = highlights.assemble(shots)
        self.plain.write_bytes(b"video")
        suggestion = dict(
            origin="default",
            scorers="HH",
            colours=rs.scoreline.DEFAULT_COLOURS,
            start=[0, 0],
            reasons=["Home", "Home"],
        )
        rs.save(rs.companion(self.plain), self.plain, events, suggestion)
        _, data = rs.existing(rs.companion(self.plain))
        self.assertEqual(len(data["goals"]), 2)
        loaded, _ = rs.read(data, self.plain, 195)
        self.assertEqual(loaded, events)
        score = rs.scoreline.Scoreline("HH")
        filters = rs.filters(loaded, score)
        self.assertIn("PLAY 01", filters)
        for i, (start, end) in enumerate([(0, 89), (90, 179), (180, 194)]):
            self.assertIn(f"{rs.scoreline.digits(score, i)}:enable='between(n,{start},{end})'", filters)
        self.assertIn(rs.scoreline.digits(score, 0), highlights.badge("Play 01", 0, 0, score, 30))

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.enterContext(patch.dict(os.environ, XDG_STATE_HOME=temp.name))
        self.plain = self.root / highlights.filename(False)
        self.output = self.root / "Highlights - With score and time.mp4"
        self.ui = batch.Desktop()
        self.ui.progress = Mock()
        self.ui.ask = Mock(side_effect=AssertionError("Unexpected question during plain export"))
        self.answer = dict(enabled=True, colours=["CF262D", "F0C023"], scorers="HA", start=[0, 0])

    def test_only_a_save_creates_one_extended_video_with_no_score(self):
        source = self.root / "save.mp4"
        self.video(source)
        groups = [("Play 01", [highlights.Angle(source, 1, True)])]
        with patch("goal_visibility.view_reason", return_value=None):
            counts = highlights.build_in(
                self.root, groups, "full", self.ui, Conflicts(lambda *_: "skip"), source
            )
        self.assertEqual(counts["Highlights videos"], 1)
        self.assertEqual(counts["Goals in highlights"], 0)
        self.assertFalse((self.root / highlights.filename(True, "Goals only")).exists())
        video = self.root / highlights.filename(True, "Extended")
        frames, chapters, _ = rs.probe(video)
        self.assertEqual(chapters[0]["tags"]["title"], "Play 01")
        _, data = rs.existing(rs.companion(video))
        timeline, _ = rs.read(data, video, frames)
        self.assertFalse(timeline[0].scored)
        self.ui.ask.assert_not_called()

    def test_requested_edit_renders_only_its_chapters_and_keeps_the_other_file(self):
        source = self.root / "wide.mp4"
        self.video(source)
        groups = [
            ("Play 01", [highlights.Angle(source, 0.6, True)]),
            ("Goal 01", [highlights.Angle(source, 1.2, True)]),
        ]
        goals = self.root / highlights.filename(False, "Goals only")
        general = self.root / highlights.filename(False, "Extended")
        conflicts = Conflicts(self.fail)
        with (
            patch("goal_visibility.view_reason", return_value=None) as check,
            patch(
                "scoreline.suggest",
                return_value=(
                    dict(
                        scorers="H",
                        start=[0, 0],
                        colours=rs.scoreline.DEFAULT_COLOURS,
                        reasons=["Home"],
                        origin="default",
                    ),
                    None,
                ),
            ),
        ):

            def render(edition, events):
                return highlights.build_in(
                    self.root,
                    events,
                    "full",
                    self.ui,
                    conflicts,
                    source,
                    score_time=False,
                    edition=edition,
                )

            self.assertEqual(render("goals", groups[:1]), {"Matches without confirmed goals": 1})
            check.assert_not_called()
            self.assertEqual(render("goals", groups)["Highlights videos"], 1)
            check.assert_called_once()
            self.assertFalse(general.exists())
            original = goals.stat().st_mtime_ns
            self.assertEqual(render("general", groups)["Other plays"], 1)
            self.assertEqual(goals.stat().st_mtime_ns, original)
        for path, titles in ((goals, ["Goal 01"]), (general, ["Play 01", "Goal 01"])):
            frames, chapters, _ = rs.probe(path)
            self.assertEqual([c["tags"]["title"] for c in chapters], titles)
            _, data = rs.existing(rs.companion(path))
            events, _ = rs.read(data, path, frames)
            self.assertEqual([e.name for e in events], titles)
        self.assertFalse(self.plain.exists())

    def video(self, source):
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-nostdin",
                "-f",
                "lavfi",
                "-i",
                pitch_source(seconds=2),
                "-f",
                "lavfi",
                "-i",
                "sine=d=2",
                "-c:v",
                "libx264",
                "-threads:v",
                "2",
                "-c:a",
                "aac",
                source,
            ],
            check=True,
        )

    def test_saved_timeline_adds_once_per_goal_with_no_cameras_or_model(self):
        camera = self.root / "Camera one.mp4"
        self.video(camera)
        groups = [
            ("Goal 01 - 1H 04m01s", [highlights.Angle(camera, 1), highlights.Angle(camera, 1)]),
            ("Goal 02 - 2H 11m31s", [highlights.Angle(camera, 1.2, True, (0.5, 1.9))]),
        ]
        with (
            patch("goal_visibility.view_reason", return_value=None),
            patch(
                "goal_direction.analyse",
                return_value=(("CF262D", "F0C023"), "H?", ["Ball →", "Unclear"], None),
            ) as analyse,
        ):
            highlights.build_in(
                self.root, groups, "all", self.ui, Conflicts(self.fail), camera, score_time=False
            )
            analyse.assert_called_once()
        camera.unlink()
        original = self.plain.read_bytes()
        sidecar = rs.companion(self.plain)
        data = json.loads(sidecar.read_text())
        self.assertEqual([goal["goal_frame"] for goal in data["goals"]], [30, 141])
        self.assertEqual(data["goals"][0]["replay_frames"], [60])
        self.assertEqual(data["score"]["scorers"], "H?")
        self.ui.ask = Mock(return_value=self.answer)
        with (
            patch("goal_direction.analyse", side_effect=AssertionError("Repeated analysis")),
            patch("goal_visibility.view_reason", side_effect=AssertionError("Repeated check")),
            patch("single_video.find_events", side_effect=AssertionError("Repeated scan")),
        ):
            self.assertEqual(rs.add(self.plain, self.ui)["exported"], 1)
        self.ui.ask.assert_called_once()
        self.assertTrue(self.ui.ask.call_args.kwargs["adding"])
        self.assertEqual([g["marker"] for g in self.ui.ask.call_args.kwargs["goals"]], [1, 4.7])
        self.assertEqual(self.plain.read_bytes(), original)
        self.assertEqual(json.loads(sidecar.read_text())["score"]["scorers"], "HA")
        self.assertEqual(rs.probe(self.plain), rs.probe(self.output))

        def audio(source):
            with av.open(source) as video:
                return [bytes(p) for p in video.demux(audio=0)]

        self.assertEqual(audio(self.plain), audio(self.output))
        digits = {}
        with av.open(self.output) as video:
            for i, frame in enumerate(video.decode(video=0)):
                if i in (29, 30, 60, 140, 141):
                    digits[i] = frame.to_ndarray(format="rgb24")[50:108, 162:280].astype(float)
        self.assertGreater(np.abs(digits[29] - digits[30]).mean(), 4)
        self.assertLess(np.abs(digits[30] - digits[60]).mean(), 2)
        self.assertLess(np.abs(digits[30] - digits[140]).mean(), 2)
        self.assertGreater(np.abs(digits[140] - digits[141]).mean(), 4)

    def test_scoring_older_clips_exports_uses_the_match_folder(self):
        for clips in ("Clips", "clips"):
            source = self.root / clips / self.plain.name
            self.assertEqual(rs.scored_target(source), self.output)
            per_camera = self.root / clips / "Main.mp4" / self.plain.name
            self.assertEqual(
                rs.scored_target(per_camera), self.root / ("Main.mp4 - " + self.output.name)
            )
        self.assertEqual(rs.scored_target(self.plain), self.output)

    def test_legacy_chapters_and_edited_marker(self):
        chapters = [
            dict(start_time=str(start), tags={"title": name})
            for start, name in [(0, "Goal 01 - Recording 00-00-02.0"), (12, "Goal 02 - 1H 03m15s")]
        ]
        self.ui.ask = Mock(return_value={"extra": "2,20.5"})
        goals, info = rs.older_reel(self.plain, 900, chapters, self.ui)
        self.assertEqual(self.ui.ask.call_args.kwargs["extra"], "00:00:02.0, 00:00:21.0")
        self.assertEqual([g.goal_frame for g in goals], [60, 615])
        self.assertEqual(info["scorers"], "??")
        self.ui.ask.return_value = {"extra": "2,11.5"}
        with self.assertRaisesRegex(ValueError, "outside its chapter"):
            rs.older_reel(self.plain, 900, chapters, self.ui)

    def test_legacy_no_chapters_and_cancel(self):
        self.video(self.plain)
        self.ui.ask = Mock(side_effect=[{"extra": "0.3,1.5"}, None])
        with self.assertRaises(Cancelled):
            rs.add(self.plain, self.ui)
        self.assertEqual([g["marker"] for g in self.ui.ask.call_args.kwargs["goals"]], [0.3, 1.5])
        self.assertEqual(list(self.root.iterdir()), [self.plain])

    def test_mismatched_edit_invalid_frames_and_links_are_rejected(self):
        self.plain.write_bytes(b"one")
        sidecar = rs.companion(self.plain)
        rs.save(sidecar, self.plain, [rs.Goal("Goal 01", 0, 100, 200, [50])], {})
        _, data = rs.existing(sidecar)
        with self.assertRaisesRegex(ValueError, "Invalid goal times"):
            rs.read(data, self.plain, 200)
        self.plain.write_bytes(b"two")
        with self.assertRaisesRegex(ValueError, "different edit"):
            rs.read(data, self.plain, 200)
        sidecar.unlink()
        sidecar.symlink_to(self.plain)
        with self.assertRaisesRegex(ValueError, "regular breakdown"):
            rs.existing(sidecar)

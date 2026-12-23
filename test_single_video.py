import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import goal_finder as gf
import single_video as single
from collision import Cancelled
from football_fixture import pitch_source


class SingleVideoTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.source = self.root / "GH010001.MP4"
        self.source.touch()
        self.ui = Mock()
        env = patch.dict(os.environ, XDG_CACHE_HOME=folder.name, XDG_STATE_HOME=folder.name)
        env.start()
        self.addCleanup(env.stop)

    def test_scan_export_and_create_highlights_from_only_one_chapter(self):
        subprocess.run(
            [
                "ffmpeg",
                "-nostdin",
                "-loglevel",
                "error",
                "-y",
                "-f",
                "lavfi",
                "-i",
                pitch_source(seconds=30),
                "-c:v",
                "libx264",
                "-threads",
                "2",
                str(self.source),
            ],
            check=True,
        )
        (self.root / "GH020001.MP4").touch()
        (self.root / "GL010001.LRV").touch()
        other = self.root / "clips/Goals/Goal 01/Other.mp4"
        other.parent.mkdir(parents=True)
        other.touch()
        self.ui.ask.return_value = dict(events=[], extra="00:00:10")
        with (
            patch.object(gf, "discover", side_effect=AssertionError("Attempted folder scan")),
            patch.object(gf, "describe", wraps=gf.describe) as describe,
        ):
            result = single.run(self.source, False, self.ui)
            describe.assert_called_once_with(self.source, allow_proxy=False)
        self.assertEqual(result["counts"], {"Goals": 1})
        output = self.root / "clips" / self.source.name
        self.assertEqual(result["location"], str(output))
        (clip,) = (output / "Goals").glob("*.mp4")
        self.assertGreater(clip.stat().st_size, 0)
        before = gf.fingerprint(clip)
        self.ui.ask.side_effect = ["reuse", dict(events=[["10", True]], extra="")]
        with patch.object(gf, "write_goal", side_effect=AssertionError("rewrote clip")):
            self.assertEqual(single.run(self.source, False, self.ui)["counts"], {"Reused": 1})
        self.assertEqual(gf.fingerprint(clip), before)
        self.ui.ask.side_effect = None
        # The highlights action must render directly from the chosen recording.
        clip.unlink()
        with patch.object(single, "find_events", side_effect=AssertionError("Lost saved review")):
            self.ui.ask.reset_mock()
            self.ui.ask.return_value = "reuse"
            result = single.run(self.source, True, self.ui)
        self.assertEqual(self.ui.ask.call_args.args, ("reuse",))
        self.assertEqual(result["counts"], {"Highlights videos": 1, "Goals in highlights": 1})
        self.assertEqual(result["location"], str(self.root))
        target = self.root / f"{self.source.name} - Highlights.mp4"
        self.assertFalse((output / "Highlights.mp4").exists())
        info = json.loads(
            subprocess.check_output(
                [
                    "ffprobe",
                    "-v",
                    "error",
                    "-of",
                    "json",
                    "-show_entries",
                    "chapter_tags=title:format=duration:stream=codec_name",
                    str(target),
                ]
            )
        )
        self.assertAlmostEqual(float(info["format"]["duration"]), 15, places=1)
        self.assertEqual(info["chapters"], [{"tags": {"title": "Goal 01 - Recording 00-00-10.0"}}])
        self.assertEqual(info["streams"][0]["codec_name"], "h264")
        self.assertFalse((self.root / "clips/Highlights.mp4").exists())
        original = target.stat()
        self.ui.ask.side_effect = ["reuse", "skip"]
        self.assertEqual(single.run(self.source, True, self.ui)["counts"], {"Highlights skipped": 1})
        self.assertEqual(target.stat().st_mtime_ns, original.st_mtime_ns)

    def test_matches_only_selected_recording_and_uses_local_clock(self):
        directory = self.root / "Clips"
        directory.mkdir()
        (directory / "Goal markers.csv").write_text(
            "Group,File,Reference time,File time,Clip\n"
            "Goal 01,Other.MP4,00:00:14,00:00:07,Other.mp4\n"
            "Goal 01,GH010001.MP4,00:00:14,00:00:01,any.mp4\n"
            "Goal candidate 02,GH010001.MP4,00:00:24,00:00:11,other.mp4\n"
            "Goal 03,GH010001.MP4,00:01:15,,\n"
            "Goal 04,GH010001.MP4,00:01:40,00:01:27,\n"
        )
        self.ui.ask.return_value = "reuse"
        with (
            patch.object(gf, "probe", return_value=(30, False)),
            patch("goal_visibility.cut_reason", return_value=None),
            patch.object(single.highlights, "build_in", return_value={"Highlights videos": 1}) as build,
        ):
            single.run(self.source, True, self.ui)
        self.assertEqual(self.ui.ask.call_args.kwargs["goals"], 1)
        name, angles = build.call_args.args[1][0]
        self.assertEqual(len(build.call_args.args[1]), 2)
        self.assertEqual(build.call_args.args[1][1][0], "Play 01 - Recording 00-00-11.0")
        self.assertEqual(build.call_args.args[1][1][1][0].marker, 11)
        self.assertEqual(name, "Goal 01 - Recording 00-00-01.0")
        self.assertEqual(angles, [single.highlights.Angle(self.source, 1, True, (0, 7))])

    def test_ignores_markers_from_before_the_recording_was_replaced(self):
        report = self.root / "Clips/Goal markers.csv"
        report.parent.mkdir()
        report.write_text("Group,File,File time\nGoal 01,GH010001.MP4,00:00:07\n")
        os.utime(report, (1, 1))
        with patch.object(gf, "probe", return_value=(30, False)):
            self.assertEqual(single.report_times(gf.describe(self.source, allow_proxy=False)), [])

    def test_goals_only_reopens_unconfirmed_times_and_preserves_plays_for_general(self):
        state = single.batch.saved_review([[self.source]]).with_suffix(".single.json")
        state.parent.mkdir()
        state.write_text('[[10, "Possible"], [35, "Possible"]]')
        self.ui.ask.side_effect = [
            "reuse",
            dict(events=[["10", False], ["35", True]], extra=""),
            "reuse",
        ]
        with (
            patch.object(gf, "probe", return_value=(60, False)),
            patch.object(single, "find_events", side_effect=AssertionError("Rescan")),
            patch("goal_visibility.cut_reason", return_value=None) as visible,
            patch.object(single.highlights, "build_in", return_value={"Highlights videos": 1}) as build,
        ):
            single.run(self.source, True, self.ui, edition="goals", score_time=False)
            visible.assert_called_once()
            self.assertEqual(build.call_args.kwargs["edition"], "goals")
            self.assertFalse(build.call_args.kwargs["score_time"])
            self.assertEqual([v[0].marker for _, v in build.call_args.args[1]], [35])
            single.run(self.source, True, self.ui, edition="general")
            self.assertEqual(build.call_args.kwargs["edition"], "general")
            self.assertTrue(build.call_args.kwargs["score_time"])
            self.assertEqual([v[0].marker for _, v in build.call_args.args[1]], [10, 35])
        self.assertEqual(json.loads(state.read_text()), [[10, "Possible"], [35, "Goal"]])

    def test_cancel_rescan_and_edit_saved_times(self):
        state = single.batch.saved_review([[self.source]]).with_suffix(".single.json")
        state.parent.mkdir()
        state.write_text('[[7, "Goal"], [18, "Possible"]]')
        original = state.read_bytes()
        part = gf.Part(self.source, self.source, 44)
        self.ui.ask.side_effect = [None, "scan", None, "review", None]
        with (
            patch.object(single, "find_events", return_value=[(28, "Possible")]) as find,
            patch("goal_visibility.cut_reason", return_value=None),
        ):
            for expected in (
                None,
                [["00:00:28.0", False]],
                [["00:00:07.0", True], ["00:00:18.0", False]],
            ):
                with self.assertRaises(Cancelled):
                    single.review(part, True, self.ui, {})
                self.assertEqual(self.ui.ask.call_args.kwargs.get("events"), expected)
                self.assertEqual(state.read_bytes(), original)
            find.assert_called_once()
        self.assertFalse((self.root / "Clips").exists())

    def test_highlights_keep_suggestions_unconfirmed(self):
        part = gf.Part(self.source, self.source, 557.28)
        proposals = [(230.3, "Possible"), (250.0, "Possible")]
        self.ui.ask.return_value = None
        with (
            patch.object(single, "find_events", return_value=proposals),
            patch("goal_visibility.cut_reason", return_value=None),
            self.assertRaises(Cancelled),
        ):
            single.review(part, True, self.ui, {})
        self.assertEqual(
            self.ui.ask.call_args.kwargs["events"], [["00:03:50.3", False], ["00:04:10.0", False]]
        )
        self.assertFalse(list(self.root.rglob("*.single.json")))

    def test_new_suggestions_ask_which_were_goals_before_render(self):
        self.ui.ask.return_value = dict(events=[["10", False], ["35", True]], extra="")
        with (
            patch.object(gf, "probe", return_value=(60, False)),
            patch.object(single, "find_events", return_value=[(10, "Possible"), (35, "Possible")]),
            patch("goal_visibility.cut_reason", return_value=None),
            patch.object(single.highlights, "build_in", return_value={"Highlights videos": 2}) as build,
        ):
            result = single.run(self.source, True, self.ui)
        self.assertEqual(result["exported"], 2)
        self.assertEqual(
            self.ui.ask.call_args.kwargs["events"], [["00:00:10.0", False], ["00:00:35.0", False]]
        )
        self.assertEqual(
            [name.split(" - ")[0] for name, views in build.call_args.args[1]], ["Play 01", "Goal 01"]
        )

    def test_no_times_prompts_once_and_allows_manual_entry_or_cancel(self):
        part = gf.Part(self.source, self.source, 30)
        self.ui.ask.side_effect = [None, dict(events=[], extra="30"), dict(events=[], extra="10, 23")]
        with patch.object(single, "find_events", return_value=[]):
            with self.assertRaises(Cancelled):
                single.review(part, True, self.ui, {})
            with self.assertRaisesRegex(ValueError, "outside"):
                single.review(part, True, self.ui, {})
            self.assertEqual(
                single.review(part, True, self.ui, {}), ([(10, "Goal"), (23, "Goal")], False)
            )
        self.assertEqual(self.ui.ask.call_count, 3)
        self.assertFalse((self.root / "Clips").exists())

    def test_refuses_nonvideo_directories_and_links(self):
        link = self.root / "Alias.mp4"
        link.symlink_to(self.source)
        text = self.root / "notes.txt"
        text.touch()
        for path in [self.root, text, link]:
            with self.assertRaisesRegex(ValueError, "one video"):
                single.run(path, False, self.ui)
        self.ui.ask.assert_not_called()

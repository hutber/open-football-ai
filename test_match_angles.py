import csv
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import numpy as np

import batch
import camera_views
import goal_finder as gf
import highlights
import match_angles as ma
import recordings
import synchronization as sync
from football_fixture import pitch_source


def view(name, offset=0, duration=120):
    p = Path(name)
    return ma.Camera(
        gf.Part(p, p, duration), p.stem, [sync.Span(0, duration, offset, duration + offset)]
    )


class MatchTests(unittest.TestCase):
    def test_goals_only_keeps_other_play_times_and_skips_their_camera_cuts(self):
        with tempfile.TemporaryDirectory() as d, patch.dict(os.environ, XDG_STATE_HOME=d):
            root = Path(d)
            ref = view(root / "wide.mp4")
            ref.source.touch()
            ui = Mock()
            ui.ask.side_effect = [
                "best",
                dict(goals="35", possible="12", kickoffs="1", cameras=[], clips=True),
            ]
            args = ma.parser().parse_args([d, "--desktop", "--highlights", "--edition", "goals"])
            with (
                patch.object(ma, "cameras", return_value=[ref]),
                patch.object(ma, "align", return_value=([], [])),
                patch.object(recordings, "proposals", return_value=[]),
                patch.object(recordings, "labelled_goals", return_value=[]),
                patch.object(ma.goal_visibility, "cut_reason", return_value=None) as checked,
                patch.object(gf, "write_goal", side_effect=lambda cuts, path, _: path.touch() or True),
                patch.object(highlights, "build", return_value={"Highlights videos": 1}) as build,
            ):
                result = ma.run(args, ui)
                self.assertEqual(result["errors"], [])
                checked.assert_called_once()
                self.assertEqual(build.call_args.kwargs["edition"], "goals")
                self.assertEqual(len(build.call_args.args[1]), 1)
            with (root / "Clips/Goal markers.csv").open(encoding="utf-8-sig") as stream:
                self.assertEqual(
                    [(r["Event"], r["Status"]) for r in csv.DictReader(stream)],
                    [("Play", "Marker only"), ("Goal", "Exported")],
                )
            self.assertFalse((root / "Clips/Goal candidates").exists())
            ui.ask.side_effect = ["reuse", "reuse"]
            self.assertTrue(ma.MatchFiles(root, args, root, ui).existing)
            args.edition = "general"
            files = ma.MatchFiles(root, args, root, ui)
            self.assertFalse(files.existing)
            self.assertEqual(files.saved["events"], [[12, "Possible"], [35, "Goal"]])

    def test_marker_only_report_restores_review_without_local_state(self):
        with tempfile.TemporaryDirectory() as d, patch.dict(os.environ, XDG_STATE_HOME=d):
            root = Path(d)
            ref, side = view(root / "wide.mp4"), view(root / "side.mov")
            for camera in (ref, side):
                camera.source.touch()
            ma.manual_timings([ref, side], {"side.mov": "0=5, 80=45"})
            side.position = "First"
            ma.export(
                root,
                [ref, side],
                [9],
                [(20, "Goal"), (36.123, "Possible")],
                Mock(),
                ma.Conflicts(self.fail),
                write_clips=False,
            )
            ui = Mock()
            ui.ask.side_effect = ["all", "reuse", None]
            args = ma.parser().parse_args([d, "--desktop", "--highlights"])
            with (
                patch.object(ma, "cameras", return_value=[ref, side]),
                patch.object(ma, "align", return_value=([99], [30])),
                patch.object(gf, "scan_part", side_effect=AssertionError("unnecessary detection")),
                self.assertRaises(ma.Cancelled),
            ):
                ma.run(args, ui)
            _, offer, review = ui.ask.call_args_list
            self.assertEqual(offer.args, ("reuse",))
            self.assertEqual((offer.kwargs["count"], offer.kwargs["goals"]), (2, 1))
            self.assertEqual(review.kwargs["goals"], "00:00:20.0")
            self.assertEqual(review.kwargs["possible"], "00:00:36.123")
            self.assertEqual(review.kwargs["kickoffs"], "00:00:09.0")
            self.assertEqual(review.kwargs["first_view"], "side.mov")
            self.assertEqual(review.kwargs["cameras"][0][2], "0=5, 80=45")
            self.assertFalse(list(root.rglob("*.match.json")))
            # A replacement camera invalidates the cross-camera report.
            os.utime(root / "Clips/Goal markers.csv", (1, 1))
            ui.ask.reset_mock()
            files = ma.MatchFiles(root, args, root, ui)
            ui.ask.assert_not_called()
            self.assertFalse(files.saved)

    def test_scan_again_ignores_all_previous_times_and_preserves_them_on_cancel(self):
        with tempfile.TemporaryDirectory() as d, patch.dict(os.environ, XDG_STATE_HOME=d):
            root = Path(d)
            main = view(root / "wide.mp4")
            main.source.touch()
            state = batch.saved_review([[main.source]])
            state.parent.mkdir()
            state.write_text("timeline,seconds,status\n1,15,Goal\n")
            state.with_suffix(".single.json").write_text('[[20, "Goal"]]')
            saved = state.with_suffix(".match.json")
            saved.write_text('{"reference":"wide.mp4", "events":[[25,"Goal"]], "kickoffs":[5]}')
            before = saved.read_bytes()
            args = ma.parser().parse_args([d, "--desktop"])
            ui = Mock()
            ui.ask.side_effect = [None, "scan", None]
            with (
                patch.object(ma, "cameras", return_value=[main]) as cameras,
                patch.object(ma, "align", return_value=([8], [78])),
                patch.object(gf, "scan_part", return_value=[]) as scan,
            ):
                with self.assertRaises(ma.Cancelled):
                    ma.run(args, ui)
                cameras.assert_not_called()
                with self.assertRaises(ma.Cancelled):
                    ma.run(args, ui)
                scan.assert_called_once()
            self.assertEqual(ui.ask.call_args.kwargs["goals"], "")
            self.assertEqual(ui.ask.call_args.kwargs["possible"], "00:01:18.0")
            self.assertEqual(ui.ask.call_args.kwargs["kickoffs"], "00:00:08.0")
            self.assertEqual(saved.read_bytes(), before)
            self.assertFalse((root / "Clips").exists())

    def test_default_clock_converts_previous_times_and_preserves_unknown_ones(self):
        with tempfile.TemporaryDirectory() as d, patch.dict(os.environ, XDG_STATE_HOME=d):
            root = Path(d)
            main, net, silent = (
                view(root / "Half Way.mp4"),
                view(root / "net.mov", 15),
                view(root / "silent.mov"),
            )
            silent.spans = []
            for c in (main, net, silent):
                c.source.touch()
            groups = gf.discover(root, root / "Goal Review")
            state = batch.saved_review(groups).with_suffix(".match.json")
            state.parent.mkdir()
            state.write_text(
                json.dumps(
                    dict(
                        reviewed_goals=True,
                        recordings=[
                            [net.source.name, 10, "Goal"],
                            [main.source.name, 26, "Possible"],
                            [silent.source.name, 9, "Possible"],
                        ],
                    )
                )
            )
            args = ma.parser().parse_args([d, "--desktop"])
            ui = Mock()
            ui.ask.side_effect = [
                "reuse",
                dict(
                    kickoffs="5", goals="25", possible="", cameras=[], clips=False, first_view="net.mov"
                ),
            ]
            with (
                patch.object(ma, "cameras", return_value=[main, net, silent]),
                patch.object(ma, "align", return_value=([5], [])),
            ):
                ma.run(args, ui)
            self.assertEqual(ui.ask.call_args.args, ("match",))
            self.assertEqual(ui.ask.call_args.kwargs["goals"], "00:00:25.0")
            self.assertEqual(ui.ask.call_args.kwargs["unmapped"], 1)
            saved = json.loads(state.read_text())
            self.assertEqual(saved["reference"], main.source.name)
            self.assertEqual(saved["first_view"], net.source.name)
            self.assertEqual(saved["unmapped"], [[silent.source.name, 9, "Possible"]])
            with (root / "Clips/Goal markers.csv").open(encoding="utf-8-sig") as f:
                rows = {row["File"]: row for row in csv.DictReader(f)}
            self.assertEqual(rows[net.source.name]["Camera position"], "First")
            self.assertEqual(rows[net.source.name]["Reference"], main.source.name)

    def test_auto_clock_prefers_full_veo_and_respects_explicit_clock(self):
        with tempfile.TemporaryDirectory() as d:
            paths = [Path(d) / name for name in ("Behind Goal.mp4", "Halfway.mov", "2021-09-11.mp4")]
            for i, p in enumerate(paths):
                p.write_bytes(b"x" * (i + 1))
            with (
                patch.object(
                    gf, "describe", side_effect=lambda p, _: gf.Part(p, p, 110, has_audio=True)
                ),
                patch.object(sync, "video_id", return_value=None),
                patch.object(camera_views, "identify", side_effect=["Goal end", "Halfway", "Veo"] * 2),
            ):
                self.assertEqual(ma.cameras([[p] for p in paths])[0].source, paths[2])
                angles = ma.cameras([[p] for p in paths], paths[0])
            self.assertEqual(angles[0].source, paths[0])
            views = [highlights.Angle(c.source, 9, c is angles[0], position=c.position) for c in angles]
            self.assertEqual(highlights.choose(views, "all")[0].path, paths[2])

    def test_audio_large_start_difference_and_unrelated_sound(self):
        rng = np.random.default_rng(7)
        samples = rng.lognormal(0, 2, (50000, 126)).astype("f")
        ref = sync.Reference(sync.fingerprint(samples, dense=True))
        excerpt = samples[37200:41000] + rng.uniform(0, 0.5, (3800, 126))
        lag = ref.match(sync.fingerprint(excerpt, dense=True))
        self.assertAlmostEqual(lag, 37200 * 256 / 12000, delta=0.1)
        noise = rng.lognormal(0, 2, excerpt.shape)
        self.assertIsNone(ref.match(sync.fingerprint(noise, dense=True)))
        self.assertIsNone(ref.match(sync.fingerprint(np.zeros_like(noise), dense=True)))

    def test_whistles_follow_a_midfield_wait(self):
        pictures = np.zeros((950, 2))
        powers = np.ones((45000, 126), dtype="f")
        for start in (95, 500):
            pictures[start - 60 : start, 0] = 1
            pictures[start : start + 6, 1] = 0.3
            i = round(start * 12000 / 256)
            powers[i : i + 12, 61:66] = 900
        # Another strong whistle away from midfield should be ignored.
        powers[19780:19801, 61:66] = 900
        starts, _ = sync.starts(powers, pictures)
        self.assertEqual(len(starts), 2)
        for detected, actual in zip(starts, [95, 500]):
            self.assertAlmostEqual(detected, actual, delta=1)
        self.assertEqual(sync.starts(powers, pictures * 0)[0], [])

    def test_drift_and_missing_chapter(self):
        c = view("net.mp4", duration=950)
        c.spans = sync.spans(
            [(50, 35), (250, 35.02), (450, 35.04), (570, None), (690, 365), (900, 365)], 950, 100
        )
        self.assertEqual(len(c.spans), 2)
        self.assertAlmostEqual(c.locate(435.035)[1], 400, places=3)
        self.assertIsNone(c.locate(600)[1])
        self.assertIsNone(c.to_reference(600))
        self.assertAlmostEqual(c.locate(1100)[1], 735)
        self.assertEqual(c.to_reference(735), 1100)

    def test_continuous_sections_respect_cuts_and_repeated_sounds(self):
        before = sync.Span(0, 900, 120, 1020)
        quiet = sync.Span(1160, 2000, 1280.03, 2120.09)
        backwards = sync.Span(2010, 2142, 1800, 1932)
        following = sync.Span(2290, 2900, 3021, 3631)
        spans = sync.continuous_sections([before, quiet, backwards, following])
        self.assertEqual(len(spans), 2)
        self.assertAlmostEqual(spans[0].local(1100), 980, delta=0.1)
        self.assertEqual(spans[-1], following)
        self.assertIsNone(spans[0].local(2810))

    def test_continuous_sections_bridge_half_time_when_the_clock_agrees(self):
        first, second = sync.Span(299, 2974, 1233, 3908), sync.Span(3440, 6414, 4373.97, 7348)
        self.assertEqual(sync.continuous_sections([first, second]), [sync.Span(299, 6414, 1233, 7348)])
        restarted = sync.Span(3440, 6414, 4380, 7354)
        self.assertEqual(len(sync.continuous_sections([first, restarted])), 2)
        late = sync.Span(3900, 6414, 4834, 7348)
        self.assertEqual(len(sync.continuous_sections([first, late])), 2)

    def test_suggestions_use_the_return_to_midfield(self):
        gray = np.full((288, 512), 108, dtype=np.uint8)
        gray[125:, 255:258] = 170
        self.assertFalse(sync.halfway(gray)[1])
        gray[146:150, 254:259] = 235
        self.assertTrue(sync.halfway(gray)[1])
        pictures = np.zeros((250, 3))
        pictures[90:98] = [1, 0.1, 1]
        powers = np.ones((12000, 126))
        for t in (55, 160):
            i = round(t * 12000 / 256)
            powers[i : i + 80, 7:65] = 60
        suggestions = sync.suggestions(powers, pictures, [10])
        self.assertEqual(len(suggestions), 1)
        self.assertAlmostEqual(suggestions[0], 55, delta=2)

    def test_cancel_before_export_does_not_save_markers(self):
        with tempfile.TemporaryDirectory() as d, patch.dict(os.environ, XDG_STATE_HOME=d):
            source = Path(d) / "veo.mp4"
            source.touch()
            camera = view(source)
            ui = Mock()
            ui.ask.side_effect = [None]
            args = ma.parser().parse_args([d, "--desktop", "--reference", source.name])
            with (
                patch.object(ma, "cameras", return_value=[camera]),
                patch.object(ma, "align", return_value=([5], [60])),
            ):
                with self.assertRaises(ma.Cancelled):
                    ma.run(args, ui)
            self.assertEqual(list(Path(d).iterdir()), [source])
            self.assertEqual(ui.ask.call_args.kwargs["goals"], "")
            self.assertEqual(ui.ask.call_args.kwargs["possible"], "00:01:00.0")

    def test_review_chapters_duplicates_and_periods(self):
        ref = view("main.mp4", duration=500)
        first = view("GH010001.mp4", 10)
        second = view("GH020001.mp4", 130)
        second.copies = [Path("also.mov")]
        groups = [[ref.source], [first.source, second.source], second.copies]
        rows = [
            dict(status="Possible", timeline=1, seconds=143),
            dict(status="Goal", timeline=2, seconds=131),
            dict(status="Goal", timeline=3, seconds=13),
            dict(status="Possible", timeline=1, seconds=241),
            dict(status="Dismissed", timeline=1, seconds=50),
        ]
        self.assertEqual(
            ma.from_review(groups, [ref, first, second], rows), [(142, "Goal"), (241, "Possible")]
        )
        self.assertEqual(ma.match_clock(241, [11, 212]), "2H 00m29s")
        self.assertEqual(ma.match_clock(142, [11, 212]), "1H 02m11s")
        info = ma.timings([ref, first, second], [11, 212])
        self.assertEqual(info[-1][2], "GH020001.mp4")
        self.assertEqual(info[-1][-2:], ["Not covered", "00:01:22.0"])
        self.assertEqual(info[1][-2:], ["00:00:01.0", "Not covered"])

    def test_manual_clock_and_invalid_values(self):
        a, b = view("side.mov"), view("aerial.mp4")
        ma.manual_timings([a, b], {"aerial.mp4": "00:22.5=1:10"})
        self.assertAlmostEqual(b.locate(70)[1], 22.5)
        self.assertIsNone(b.locate(40)[1])
        for wrong in ("", "2=500", "nan=0", "-1=10", "1:00=2=3"):
            with self.assertRaises(ValueError):
                ma.manual_timings([a, b], {"aerial.mp4": wrong})
        for times in ([4, 3], [5, 5], [0, 124]):
            with self.assertRaises(ValueError):
                ma.checked_times(times, 120)


class VideoTests(unittest.TestCase):
    def test_recursive_groups_keep_camera_clocks_and_outputs_separate(self):
        with (
            tempfile.TemporaryDirectory() as d,
            patch.dict(os.environ, XDG_CACHE_HOME=d, XDG_STATE_HOME=d),
        ):
            root = Path(d) / "Season"
            nested = root / "January" / "Away"
            nested.mkdir(parents=True)
            for name, color in (("wide.mp4", "blue"), ("net.mp4", "red")):
                subprocess.run(
                    [
                        "ffmpeg",
                        "-v",
                        "error",
                        "-nostdin",
                        "-f",
                        "lavfi",
                        "-i",
                        pitch_source("160x90", 10, color, 20),
                        "-g",
                        "10",
                        "-c:v",
                        "libx264",
                        root / name,
                    ],
                    check=True,
                )
                shutil.copyfile(root / name, nested / name)

            def review(goal, offset):
                return dict(
                    kickoffs="1",
                    goals=goal,
                    possible="",
                    clips=True,
                    cameras=[["net.mp4", "Unmatched", f"0={offset}"]],
                )

            ui = Mock()
            ui.ask.side_effect = [review("10", 1), review("14", 3)]
            args = ma.parser().parse_args([str(root), "--desktop-tree"])
            result = ma.run(args, ui)
            self.assertEqual([call.args[0] for call in ui.ask.call_args_list], ["match", "match"])
            self.assertTrue(
                all(Path(call.kwargs["reference"]).name == "wide.mp4" for call in ui.ask.call_args_list)
            )
            self.assertEqual(result["errors"], [])
            self.assertEqual(result["folders"], 2)
            self.assertEqual(result["exported"], 4)
            self.assertEqual(result["counts"]["Goals"], 2)
            self.assertEqual(result["location"], str(root))
            for folder, seconds, local in ((root, "09", 9), (nested, "13", 11)):
                directory = folder / "Clips"
                goal = directory / "Goals" / f"Goal 01 - 1H 00m{seconds}s"
                self.assertEqual(sorted(p.name for p in goal.iterdir()), ["net.mp4", "wide.mp4"])
                with (directory / "Goal markers.csv").open(encoding="utf-8-sig") as f:
                    net = next(row for row in csv.DictReader(f) if row["File"] == "net.mp4")
                self.assertEqual(gf.elapsed(net["File time"]), local)

            # Existing exports must never become inputs. Matching cuts stay in place.
            ui.ask.reset_mock()
            ui.ask.side_effect = ["reuse", "reuse", review("10", 1), review("14", 3)]
            rerun = ma.run(args, ui)
            self.assertEqual(rerun["folders"], 2)
            self.assertEqual(rerun["counts"]["Reused"], 4)
            self.assertEqual(rerun["exported"], 0)
            prompts = [call.kwargs for call in ui.ask.call_args_list if call.args[0] == "match"]
            self.assertEqual([p["goals"] for p in prompts], ["00:00:10.0", "00:00:14.0"])

    def test_recursive_skip_failure_and_cancel(self):
        with tempfile.TemporaryDirectory() as d, patch.dict(os.environ, XDG_STATE_HOME=d):
            root = Path(d)
            for name in ("A", "B", "C", "D"):
                (root / name).mkdir()
                (root / name / "main.mp4").touch()
            args = ma.parser().parse_args([d, "--desktop-tree"])
            ui = Mock()
            ui.ask.side_effect = [
                {"skip": True},
                {"skip": True},
                dict(kickoffs="", goals="", possible="", cameras=[], clips=False),
            ]

            def describe(path, allow_proxy):
                if path.parent.name == "B":
                    raise ValueError("Invalid recording")
                return view(path).part

            with (
                patch.object(gf, "describe", side_effect=describe),
                patch.object(sync, "video_id", return_value=None),
                patch.object(ma.gf, "scan_part", return_value=[]),
            ):
                result = ma.run(args, ui)
                self.assertEqual(result["folders"], 4)
                self.assertEqual(result["counts"]["Folders skipped"], 2)
                self.assertEqual(result["errors"], [f"{root / 'B'}: Invalid recording"])
                self.assertEqual(list(root.glob("*/Clips")), [root / "D/Clips"])
                self.assertIn("Folder 4 of 4", ui.ask.call_args.kwargs["batch_folder"])
                messages = ui.send.call_args_list
                self.assertEqual([m.args[0] for m in messages[:4]], ["scan_queue"] * 4)
                self.assertEqual(
                    [m.kwargs["paths"] for m in messages[:4]],
                    [[str(root / name / "main.mp4")] for name in "ABCD"],
                )
                failed = [m.kwargs for m in messages if m.kwargs.get("state") == "failed"]
                self.assertEqual([m["path"] for m in failed], [str(root / "B/main.mp4")])
                self.assertEqual(failed[0]["detail"], "Invalid recording")
                ui.ask.side_effect = [None]
                with self.assertRaises(ma.Cancelled):
                    ma.run(args, ui)

    def test_reference_remux_sync_export_and_reuse(self):
        with (
            tempfile.TemporaryDirectory() as root,
            patch.dict(os.environ, XDG_CACHE_HOME=root, XDG_STATE_HOME=root),
        ):
            folder = Path(root)

            # A changing mixture of tones, with a different crowd sound every 300 ms.
            rng = np.random.default_rng(927)
            hz = rng.uniform(380, 4600, (320, 5))
            t = np.arange(3600) / 12000
            samples = np.sin(2 * np.pi * t * hz[:, :, None]).sum(axis=1) * 5300
            sound = folder / "crowd.raw"
            samples.astype("<i2").tofile(sound)

            def make(name, color, offset=None):
                cmd = [
                    "ffmpeg",
                    "-nostdin",
                    "-v",
                    "error",
                    "-f",
                    "lavfi",
                    "-i",
                    pitch_source("160x90", 10, color),
                ]
                if offset is None:
                    cmd += ["-f", "s16le", "-ar", "12000", "-i", str(sound)]
                else:
                    cmd += ["-ss", str(offset), "-i", str(folder / "wide.mov")]
                cmd += [
                    "-map",
                    "0:v:0",
                    "-map",
                    "1:a:0",
                    "-t",
                    "96" if offset is None else "64",
                    "-c:v",
                    "libx264",
                    "-g",
                    "10",
                    "-bf",
                    "0",
                    "-c:a",
                    "pcm_s16le",
                    str(folder / name),
                ]
                subprocess.run(cmd, check=True)

            make("wide.mov", "red")
            make("net.mov", "blue", 23.4)
            shutil.copyfile(folder / "net.mov", folder / "same.mov")

            groups = gf.discover(folder, folder / "Goal Review")
            angles = ma.cameras(groups)
            sets = recordings.match_recordings(angles, ma.cache_dir(), Mock())
            self.assertEqual([len(group) for group in sets], [2])
            self.assertAlmostEqual(sets[0][1].locate(40)[1], 16.6, delta=0.2)

            def run(*extra):
                args = ma.parser().parse_args([root, "--reference", "wide.mov", *extra])
                return ma.run(args, Mock())

            result = run(
                "--kickoff", "00:08", "--kickoff", "01:00", "--goal", "40", "--possible", "73", "--save"
            )
            self.assertEqual(result["errors"], [])
            self.assertEqual(result["exported"], 4)
            self.assertEqual(result["counts"]["Camera views"], 2)
            clips = folder / "Clips"
            self.assertEqual(len(list((clips / "Goals" / "Goal 01 - 1H 00m32s").glob("*.mp4"))), 2)
            self.assertEqual(len(list((clips / "Goal candidates").glob("*/*.mp4"))), 2)
            with (clips / "Goal markers.csv").open(encoding="utf-8-sig") as f:
                rows = list(csv.DictReader(f))
            self.assertAlmostEqual(gf.elapsed(rows[1]["File time"]), 16.6, delta=0.2)
            self.assertTrue(all((clips / row["Clip"]).is_file() for row in rows))
            with (clips / "Camera timings.csv").open(encoding="utf-8-sig") as f:
                timings = list(csv.DictReader(f))
            self.assertEqual(len(timings), 3)
            self.assertEqual(timings[-1]["Kick-off 1"], "Not covered")
            self.assertAlmostEqual(gf.elapsed(timings[-1]["Kick-off 2"]), 36.6, delta=0.2)
            with patch.object(sync, "align", side_effect=AssertionError("cache was not used")):
                self.assertEqual(run("--skip-existing")["counts"]["Skipped"], 4)
                self.assertEqual(run("--replace", "--markers-only")["exported"], 0)

import csv
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import camera_views
import goal_finder as gf
import highlights as h
import match_angles as ma
from collision import Conflicts
from folders import VIDEO, video_folders
from football_fixture import pitch_source


class HighlightsTests(unittest.TestCase):
    def test_halfway_leads_with_a_different_clock_in_every_style(self):
        net = h.Angle(Path("Behind Goal.mp4"), 9, True)
        for label in ("Veo", "Half Way", "Half_Line", "Halfway Camera 2", "Centre Line", "Midfield"):
            wide = h.Angle(Path(label + ".mp4"), 9)
            for style in ("full", "best", "all"):
                self.assertEqual(h.choose([net, wide], style), [wide, net])
        first = h.Angle(Path("Camera 3.mp4"), 9, position="First")
        slow = h.Angle(Path("Half line.mp4"), 3.5, slow_motion=True)
        self.assertEqual(h.choose([net, slow, wide], "full"), [wide, slow, net])
        self.assertEqual(h.choose([net, wide, first], "best"), [first, wide, net])

    def test_halfway_checked_at_full_length_before_replays_and_falls_back_per_play(self):
        end = h.Angle(Path("Behind goal.mp4"), 9, True)
        centre = h.Angle(Path("Half-way.mp4"), 9)
        groups = [("Goal 01", [end, centre]), ("Play 01", [end, centre])]
        with patch(
            "goal_visibility.view_reason", side_effect=[None, None, "Off camera", None]
        ) as visibility:
            kept, _ = h.football_groups(groups, "best", Mock())
        self.assertEqual(kept, [("Goal 01", [centre, end]), ("Play 01", [end])])
        self.assertEqual(
            [(c.args[0], c.kwargs["short_replay"]) for c in visibility.call_args_list],
            [(centre, False), (end, True), (centre, False), (end, False)],
        )

    def test_old_reports_prefer_halfway_over_reference_and_manual_folders_do_too(self):
        net = self.angle("Goal 01", "Behind Goal.mp4")
        wide = self.angle("Goal 01", "Side.mp4")
        rows = [
            dict(
                Group="Goal 01",
                File=p.name,
                Camera=label,
                Clip=str(p.relative_to(self.clips)),
                Status="Exported",
                Reference=net.name,
                **{"Reference time": "24", "In clip": "9"},
            )
            for p, label in ((net, "Behind goal"), (wide, "Half line"))
        ]
        self.assertEqual(h.from_markers(self.clips, rows)[0][1][0].path, wide)
        with patch.object(camera_views, "identify", side_effect=["Goal end", "Veo"]):
            self.assertEqual(h.read_groups(self.clips)[0][1][0].path, wide)

    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.clips = self.root / "Clips"

    def angle(self, name="Goal 01", camera="Veo.mp4"):
        p = self.clips / "Goals" / name / camera
        p.parent.mkdir(exist_ok=True, parents=True)
        p.touch()
        return p

    def test_week_shortcut_reads_exported_goals_without_discovering_recordings(self):
        clips = self.root / "clips"
        clips.mkdir()
        (self.root / "Original.MOV").touch()
        args = ma.parser().parse_args(["--desktop", "--highlights", "--clips-only", str(self.root)])
        with patch.object(gf, "discover", side_effect=AssertionError("scanned original")):
            with self.assertRaisesRegex(ValueError, "No saved goal clips"):
                ma.MatchFiles(self.root, args, self.root, Mock())
            for name in (
                "1 01-01-03 - Goal.mp4",
                "2 00-31-42 - Goal.mp4",
                "3 00-35-21 - Goal candidate.mp4",
                "Goal 04 - 00-45-00_merged.mp4",
                "Highlights.mp4",
            ):
                (clips / name).touch()
            (clips / "4 00-39-01 - Goal.mp4").symlink_to(self.root / "Original.MOV")
            files = ma.MatchFiles(self.root, args, self.root, Mock())
        self.assertEqual(
            [name for name, _ in files.existing],
            ["Goal 01 - Recording 00-31-42", "Goal 02 - Recording 01-01-03"],
        )
        self.assertEqual(len(files.states), 2)
        (clips / "Goals").mkdir()
        (clips / "Goals" / "Goal 01 - 00-00-04.5.mp4").touch()
        self.assertEqual(h.read_groups(clips)[0][1][0].marker, 4.5)
        (clips / "Goal markers.csv").write_text("Group,Clip\n")
        self.assertEqual(h.read_groups(clips), [])

    def test_only_estimated_markers_retry_an_off_camera_check(self):
        source = self.root / "camera.mp4"
        groups = [("Goal 01", [h.Angle(source, 9, True, estimated_marker=True)])]
        with (
            patch.object(gf, "probe", return_value=(19, True)),
            patch("goal_visibility.view_reason", side_effect=[h.goal_visibility.OFF_CAMERA, None]),
        ):
            kept, _ = h.football_groups(groups, "full", Mock())
        self.assertEqual(kept[0][1][0].marker, 11)
        with patch("goal_visibility.view_reason", return_value="No football") as check:
            self.assertFalse(h.football_groups(groups, "full", Mock())[0])
            check.assert_called_once()
        with patch("goal_visibility.view_reason", return_value=h.goal_visibility.OFF_CAMERA) as check:
            marked = [("Goal 01", [h.Angle(source, 9, True)])]
            self.assertFalse(h.football_groups(marked, "full", Mock())[0])
            check.assert_called_once()

    def test_report_orders_groups_ignores_candidates_and_reexports(self):
        main = self.angle("Goal 03")
        net = self.angle("Goal 03", "net.mp4")
        later = self.angle("Goal 05")
        self.angle("Goal 03", "other_merged.mp4")
        self.angle("Goal 06")

        def marker(path, time):
            return {
                "Group": path.parent.name,
                "Clip": str(path.relative_to(self.clips)),
                "Reference time": time,
                "Reference": "Veo.mp4",
                "File": path.name,
                "Status": "Exported",
                "File time": "00:00:42",
            }

        rows = [
            marker(later, "00:01:05"),
            dict(marker(net, "00:00:29"), **{"In clip": "00:00:07.2"}),
            marker(main, "00:00:29"),
            marker(main, "00:00:29"),
            dict(marker(net, "00:00:40"), Group="Goal candidate 01", Clip="Goal candidates/file.mp4"),
        ]
        groups = h.from_markers(self.clips, rows)
        self.assertEqual([g[0] for g in groups], ["Goal 03", "Goal 05"])
        self.assertEqual(
            groups[0][1],
            [h.Angle(main, 9, True, position="Veo"), h.Angle(net, 7.2, position="Goal end")],
        )
        with self.assertRaises(ValueError):
            h.from_markers(self.clips, [dict(rows[0], Clip="../elsewhere.mp4")])

    def test_selected_replays_and_all_angles(self):
        views = [
            h.Angle(Path(name + ".mp4"), 9)
            for name in ["Veo", "Left Left", "Right Right", "Left Right", "Side"]
        ]
        with patch.object(h, "activity", side_effect=[0.11, 0.02, 0.10, 0.112]):
            self.assertEqual(h.choose(views, "best"), [views[0], views[-1], views[1]])
        with patch.object(h, "activity", side_effect=[0.14, 0.02, 0.1, 0.112]):
            self.assertEqual(h.choose(views, "best"), [views[0], views[1], views[3]])
        for style in ["all", "full"]:
            self.assertEqual(h.choose(views, style), views)

    def test_tree_with_exported_groups_only_and_skip_all(self):
        matches = [self.root / "First", self.root / "December" / "Second"]
        for folder in matches:
            self.clips = folder / "clips"
            self.angle()
            (folder / "Highlights.mp4").write_bytes(b"keep")
        self.assertEqual(list(video_folders(self.root, True)), [])
        self.assertCountEqual(
            list(video_folders(self.root, True, include_goals=True)), list(map(str, matches))
        )
        ui = Mock()
        ui.ask.side_effect = ["best", "skip-all"]
        args = ma.parser().parse_args(["--desktop-tree", "--highlights", str(self.root)])
        result = ma.run(args, ui)
        self.assertEqual(result["counts"]["Highlights skipped"], 2)
        self.assertEqual(result["errors"], [])
        self.assertEqual(ui.ask.call_count, 2)
        self.assertEqual((folder / "Highlights.mp4").read_bytes(), b"keep")
        args = ma.parser().parse_args(["--recursive", "--highlights", "--skip-existing", str(self.root)])
        self.assertEqual(ma.run(args, Mock())["folders"], 2)

    def test_plain_tree_uses_its_own_output_for_every_match(self):
        for folder in (self.root / "A", self.root / "B"):
            self.clips = folder / "Clips"
            self.angle()
            (folder / "Highlights.mp4").write_bytes(b"scored")
            (folder / h.filename(False)).write_bytes(b"plain")
        ui = Mock()
        ui.ask.side_effect = ["full", "skip-all"]
        args = ma.parser().parse_args(
            ["--desktop-tree", "--highlights", "--no-score-time", str(self.root)]
        )
        result = ma.run(args, ui)
        self.assertEqual(result["counts"]["Highlights skipped"], 2)
        style, conflict = ui.ask.call_args_list
        self.assertEqual(style.kwargs["filename"], h.filename(False))
        self.assertEqual(conflict.kwargs["stage"], "highlights")
        self.assertEqual(Path(conflict.kwargs["target"]), self.root / "A" / h.filename(False))

    def test_finished_highlights_are_excluded_from_future_camera_scans(self):
        for edition in ("", "Extended", "Goals only"):
            for score_time in (True, False):
                for prefix in ("", "Side camera.MOV - "):
                    (self.root / (prefix + h.filename(score_time, edition))).touch()
        (self.root / "Highlights - Goals only - With score and time.mp4").touch()
        self.assertEqual(list(video_folders(self.root, True, include_goals=True)), [])
        recording = self.root / "Highlights camera.mp4"
        recording.touch()
        self.assertEqual(gf.discover(self.root, self.root / "Goal Review"), [[recording]])
        selected = self.root / h.filename(False)
        self.assertEqual(gf.discover(selected, self.root / "Goal Review"), [[selected]])

    def test_failure_keeps_existing_file(self):
        self.angle()
        target = self.root / "Highlights.mp4"
        target.write_bytes(b"keep")
        with (
            patch("goal_visibility.view_reason", return_value=None),
            patch.object(h, "render_shot", side_effect=ValueError("failed shot")),
            self.assertRaises(ValueError),
        ):
            h.build(
                self.root, h.read_groups(self.clips), "best", Mock(), Conflicts(lambda *_: "replace")
            )
        self.assertEqual(target.read_bytes(), b"keep")
        self.assertEqual(list(self.root.glob(".highlights-*")), [])

    def test_existing_highlights_list_tracks_clips_and_render_failures(self):
        first = self.angle("Goal 01")
        second = self.angle("Goal 02")
        (self.root / "unused.mp4").touch()
        ui = Mock()
        ui.ask.return_value = "all"
        args = ma.parser().parse_args(["--desktop", "--highlights", str(self.clips / "Goals")])
        with (
            patch("goal_visibility.view_reason", side_effect=["No play", None]),
            patch.object(h.scoreline, "suggest", return_value=({}, None)),
            patch.object(h, "render_shot", side_effect=ValueError("failed shot")),
            self.assertRaisesRegex(ValueError, "failed shot"),
        ):
            ma.run(args, ui)
        queue, *updates = ui.send.call_args_list
        self.assertEqual(queue.args, ("scan_queue",))
        self.assertEqual(queue.kwargs["root"], str(self.root))
        self.assertEqual(queue.kwargs["paths"], [str(first), str(second)])
        states = [c.kwargs for c in updates if c.args[0] == "scan_status"]
        self.assertEqual(
            [s["state"] for s in states if s["path"] == str(first)], ["checking", "skipped"]
        )
        self.assertEqual([s["state"] for s in states[-2:]], ["rendering", "failed"])
        self.assertEqual(states[-1]["path"], str(second))
        self.assertEqual(states[-1]["detail"], "failed shot")

    def test_new_group_and_reuse_mixed_media(self):
        wide = self.root / "wide.mp4"
        net = self.root / "net.mov"
        for path, resolution, rate in [(wide, "144x80", 24), (net, "80x144", 50)]:
            cmd = [
                "ffmpeg",
                "-v",
                "error",
                "-nostdin",
                "-f",
                "lavfi",
                "-i",
                pitch_source(resolution, rate),
            ]
            if path == wide:
                cmd += ["-f", "lavfi", "-i", "sine=frequency=550:sample_rate=44100"]
            subprocess.run(cmd + ["-c:v", "libx264", "-g", "10", "-t", "3", str(path)], check=True)
        args = ma.parser().parse_args(
            [
                str(self.root),
                "--highlights",
                "--reference",
                "wide.mp4",
                "--goal",
                "1",
                "--anchor",
                "net.mov@1=1",
            ]
        )
        ui = Mock()
        with patch.dict(os.environ, XDG_CACHE_HOME=str(self.root), XDG_STATE_HOME=str(self.root)):
            result = ma.run(args, ui)
        self.assertEqual(result["errors"], [])
        self.assertEqual(result["counts"]["Highlights videos"], 1)
        self.assertEqual(result["counts"]["Replays"], 1)
        self.assertEqual(result["exported"], 3)
        with (self.clips / "Goal markers.csv").open(encoding="utf-8-sig") as stream:
            self.assertEqual([r["In clip"] for r in csv.DictReader(stream)], ["00:00:01.0"] * 2)
        self.assertEqual(result["location"], str(self.root))
        target = self.root / "Highlights.mp4"
        info = json.loads(
            subprocess.check_output(
                ["ffprobe", "-v", "error", "-of", "json", "-show_streams", "-show_chapters", str(target)]
            )
        )
        self.assertEqual(info["streams"][0]["width"], 1920)
        self.assertEqual(info["streams"][1]["codec_name"], "aac")
        self.assertAlmostEqual(float(info["streams"][0]["duration"]), 6, delta=0.2)
        self.assertEqual(len(info["chapters"]), 1)
        self.assertEqual(info["chapters"][0]["tags"]["title"], "Goal 01 - Recording 00-00-01.0")
        args = ma.parser().parse_args(["--highlights", "--skip-existing", str(self.clips / "Goals")])
        with patch.object(ma, "align", side_effect=AssertionError("rescan")):
            result = ma.run(args, ui)
            self.assertEqual(result["counts"]["Highlights skipped"], 1)
            self.assertEqual(result["location"], str(self.root))

        # Switch graphics without rematching the cameras or regenerating either angle.
        ui.ask.side_effect = ["best", "reuse"]
        args = ma.parser().parse_args(["--desktop", "--highlights", "--no-score-time", str(self.root)])
        with (
            patch.object(ma, "cameras", side_effect=AssertionError("rescan")),
            patch.object(ma.gf, "write_goal", side_effect=AssertionError("re-exported camera")),
        ):
            result = ma.run(args, ui)
        self.assertEqual(result["exported"], 1)
        self.assertTrue((self.root / h.filename(False)).is_file())
        self.assertTrue(target.is_file())
        prompt = ui.ask.call_args
        self.assertEqual(prompt.args, ("reuse",))
        self.assertEqual(
            (prompt.kwargs["mode"], prompt.kwargs["count"], prompt.kwargs["goals"]), ("grouped", 1, 1)
        )
        # A lost angle must reopen the original marker, not silently drop the replay.
        next((self.clips / "Goals").glob("*/*.mp4")).unlink()
        ui.ask.side_effect = ["reuse"]
        files = ma.MatchFiles(self.root, args, self.root, ui)
        self.assertFalse(files.existing)
        self.assertEqual(files.saved["events"], [(1, "Goal")])
        self.assertEqual(files.saved["anchors"], {"net.mov": "1=1"})
        self.assertEqual(set(files.states), {wide, net})

    def test_menu_install_twice_then_uninstall(self):
        env = dict(os.environ, XDG_CONFIG_HOME=str(self.root), XDG_DATA_HOME=str(self.root / "data"))
        tree = self.root / "nemo/actions-tree.json"
        tree.parent.mkdir()
        other = {"type": "submenu", "uuid": "nemo-merge", "children": []}
        tree.write_text(
            json.dumps(
                {"toplevel": [other, {"type": "submenu", "uuid": "nemo-football-goals", "children": []}]}
            )
        )

        def install(*args):
            subprocess.run(
                [sys.executable, str(Path(__file__).with_name("install.py")), *args],
                env=env,
                check=True,
                stdout=subprocess.PIPE,
            )
            return json.loads(tree.read_text())["toplevel"]

        self.assertEqual(install(), install())
        sibling, menu = json.loads(tree.read_text())["toplevel"]
        self.assertEqual(sibling, other)
        current, subfolders, goals, file_menu = menu["children"]
        self.assertEqual(current["user-label"], "Current")
        self.assertEqual(subfolders["user-label"], "Subfolders")
        self.assertEqual(goals["user-label"], "Get goals from this file")
        directory = self.root / "data/nemo/actions"

        def choices(submenu, mode):
            self.assertEqual(submenu["type"], "submenu")
            self.assertEqual(submenu["user-label"], "Highlights")
            children = submenu["children"]
            self.assertEqual(
                [item["user-label"] for item in children], ["With score/time", "Without score/time"]
            )
            for item, command in zip(children, (mode, mode + "-plain")):
                self.assertEqual(item["type"], "action")
                definition = (directory / item["uuid"]).read_text().splitlines()
                self.assertIn(f"Exec=<nemo-football-goals {command} %F>", definition)
                condition = "file" if mode == "file-highlights" else mode
                self.assertIn(f"Conditions=exec <nemo-football-goals check {condition} %F>;", definition)
            return children

        add_score = current["children"][-1]
        veo = current["children"][-2]
        definition = (directory / veo["uuid"]).read_text().splitlines()
        self.assertIn("Selection=single", definition)
        self.assertIn("Exec=<nemo-football-goals veo-player %F>", definition)
        self.assertIn("Extensions=.mp4;", definition)
        self.assertEqual(add_score["user-label"], "Add score line")
        self.assertIn(
            "Exec=<nemo-football-goals file-score %F>", (directory / add_score["uuid"]).read_text()
        )
        for item in [goals, add_score, *choices(file_menu, "file-highlights")]:
            definition = (directory / item["uuid"]).read_text().splitlines()
            self.assertIn("Selection=single", definition)
            self.assertIn("Extensions=" + ";".join(sorted(VIDEO)) + ";", definition)
            self.assertIn("Conditions=exec <nemo-football-goals check file %F>;", definition)
        self.assertIn(
            "Exec=<nemo-football-goals file-goals %F>", (directory / goals["uuid"]).read_text()
        )

        def visible(mode, *paths):
            return (
                subprocess.run([directory / "nemo-football-goals", "check", mode, *paths]).returncode
                == 0
            )

        movie = self.root / "Camera one's game.MP4"
        movie.touch()
        link = self.root / "link.mp4"
        link.symlink_to(movie)
        self.assertTrue(visible("file", movie))
        self.assertFalse(visible("file", movie, link))
        self.assertFalse(visible("file", self.root))
        self.assertFalse(visible("file", tree))
        self.assertFalse(visible("file", link))
        self.assertFalse(visible("here", movie))
        self.assertTrue(visible("here", self.root))
        for scope, mode in [(current, "highlights"), (subfolders, "highlights-tree")]:
            expected = ["Run here", "Group all goals", "Highlights"]
            if scope is current:
                expected.extend(["Player highlights (Veo)", "Add score line"])
            self.assertEqual(
                [item["user-label"] for item in scope["children"]],
                expected,
            )
            self.assertTrue(visible(mode, self.root))
            self.assertFalse(visible(mode, movie))
            choices(scope["children"][2], mode)
            for item in scope["children"][:2]:
                self.assertTrue((directory / item["uuid"]).is_file())
        self.assertEqual(install("--uninstall"), [other])
        self.assertEqual(list(directory.iterdir()), [])

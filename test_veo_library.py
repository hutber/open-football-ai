"""Regression tests for the recording library, game processing, and player navigation."""

import io
import json
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from contextlib import ExitStack, nullcontext
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlencode

import test_veo
import veo_actions
import veo_lineup
import veo_progress
from veo import Local
from veo_library import Library


class LibraryTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.root = self.base / "Football"
        self.match = self.root / "Winchmore_Hill" / "Week 2 & 3"
        self.match.mkdir(parents=True)
        context = patch.dict(
            "os.environ",
            XDG_CACHE_HOME=str(self.base / "cache"),
            XDG_STATE_HOME=str(self.base / "state"),
        )
        context.start()
        self.addCleanup(context.stop)
        self.library = Library(self.root)

    def test_browse_clubs_paths_and_formats(self):
        for name in ("Norsemen", "Bulletboys", "Mayfield", "Arsenal"):
            (self.root / name).mkdir()
        (self.root / "Touchline").mkdir()
        (self.root / "escape").symlink_to(self.base, target_is_directory=True)
        for name in ["game10.MOV", "game2.avi", "game3.mpg", "game4.wmv", "game5.divx", "file.txt"]:
            (self.match / name).touch()
        (self.base / "outside.mp4").touch()
        (self.root / "fake.mp4").symlink_to(self.base / "outside.mp4")
        root = self.library.browse("")
        self.assertEqual(
            [f["club"] for f in root["folders"]],
            [None, "Bulletboys", "Mayfield", "Norsemen", "Winchmore Hill"],
        )
        self.assertEqual(root["videos"], [])
        nested = self.library.browse("Winchmore_Hill/Week 2 & 3")
        self.assertEqual(
            [v["name"] for v in nested["videos"]],
            ["game2.avi", "game3.mpg", "game4.wmv", "game5.divx", "game10.MOV"],
        )
        for path in (
            "../outside.mp4",
            "fake.mp4",
            "escape/outside.mp4",
            "/etc/hosts",
            "Winchmore_Hill/Week 2 & 3/file.txt",
        ):
            with self.assertRaises(ValueError):
                self.library.game(path)
        with self.assertRaises(ValueError):
            self.library.browse("Winchmore_Hill/..")

    def test_week_shortcuts_and_saved_breakdown(self):
        path = str(self.match.relative_to(self.root))
        (self.match / "Camera.mov").touch()
        (self.match / "Highlights - No score or time.mp4").touch()
        (self.match / "Highlights - No score or time.score.json").touch()
        clips = self.match / "clips"
        clips.mkdir()
        (clips / "1 00-32-53 - Goal.mp4").touch()
        (clips / "Goal candidate 02 - 00-33-54.mp4").touch()
        single = clips / "Camera.mov" / "Goals"
        single.mkdir(parents=True)
        (single / "Goal 01 - Recording 00-32-53.0.mp4").touch()
        result = self.library.browse(path)
        self.assertEqual(result["clip_tools"], dict(path=path + "/clips", loose=1, recordings=True))
        self.assertEqual([v["breakdown"] for v in result["videos"]], [False, True])
        self.assertTrue(all(v["clip_actions"] for v in result["videos"]))
        self.assertEqual(result["videos"][0]["goals_path"], path + "/clips/Camera.mov/Goals")
        self.assertEqual(result["videos"][0]["goal_count"], 1)
        (self.match / "Camera.mov").unlink()
        (clips / "Goals" / "Goal 01").mkdir(parents=True)
        (clips / "Goals" / "Goal 01" / "Camera.mp4").touch()
        self.assertEqual(
            self.library.browse(path)["clip_tools"],
            dict(path=path + "/clips", grouped=True, recordings=False),
        )

    def test_shortcut_scope_and_progress(self):
        path = str(self.match.relative_to(self.root))
        source = self.match / "Camera & B #2.mp4"
        source.touch()
        video = str(source.relative_to(self.root))
        for mode in veo_actions.FILE_MODES | veo_actions.FOLDER_MODES:
            file = mode in veo_actions.FILE_MODES
            folder, argv = veo_actions.command(self.library, video if file else path, mode)
            self.assertEqual(folder, self.match)
            self.assertEqual(argv[-2:], [mode, str(source if file else self.match)])
            if "highlights" in mode:
                for edition in ("general", "goals"):
                    _, request = veo_actions.command(
                        self.library, video if file else path, mode, edition
                    )
                    self.assertEqual(request, [*argv, edition])
            else:
                with self.assertRaises(ValueError):
                    veo_actions.command(self.library, video if file else path, mode, "goals")
        (self.match / "outside.mp4").symlink_to(source)
        for target, mode in (
            ("../outside", "here"),
            (path, "delete"),
            (path, "file-goals"),
            (video, "match"),
            (path + "/outside.mp4", "file-score"),
        ):
            with self.assertRaises(ValueError):
                veo_actions.command(self.library, target, mode)
        single = Library(self.match, single=source)
        with self.assertRaises(ValueError):
            veo_actions.command(single, "", "here")
        with patch.dict("os.environ", DISPLAY=":1"), patch("veo_actions.subprocess.Popen") as launch:
            process = launch.return_value
            process.stdout = io.StringIO('{"kind":"review"}\n{"kind":"done","exported":1}\n')
            with patch("veo_actions.threading.Thread") as thread:
                self.library.clips.launch(self.library, video, "file-goals")
                with self.assertRaisesRegex(ValueError, "already working"):
                    self.library.clips.launch(self.library, path, "here")
                self.assertEqual(launch.call_count, 1)
                self.library.clips.follow(*thread.call_args.kwargs["args"])
        status = self.library.clips.status(self.match)
        self.assertFalse(status["running"])
        self.assertEqual(status["message"], "1 file exported.")

    def test_week_folders_sort_by_number_across_naming_styles(self):
        names = [
            "Week 2 - 6-0 W Alexandra Park",
            "Week_3_4-3_W_Broomfield",
            "week-09 Cup",
            "Week10 League",
            "Week_25_EBOG_Away_League",
            "Week 26 - Final Shared",
            "Week 26 - Sal Final - Away",
            "Week_26_Sal_Final_Away",
            "Week_27_Home_AP_6",
        ]
        for name in reversed(names):
            (self.match / name).mkdir()
        parent = str(self.match.relative_to(self.root))
        result = self.library.browse(parent)
        self.assertEqual([f["path"] for f in result["folders"]], [f"{parent}/{n}" for n in names])

    def test_folder_progress_uses_one_lookup_and_survives_database_outage(self):
        (self.match.parent / "Week 4").mkdir()
        path = str(self.match.relative_to(self.root))
        with patch("veo_progress.load", return_value={path: "finished"}) as load:
            result = self.library.browse("Winchmore_Hill")
            load.assert_called_once()
            self.assertCountEqual(load.call_args.args[1], [path, "Winchmore_Hill/Week 4"])
            self.assertEqual([f["progress"] for f in result["folders"]], ["finished", "not_started"])
        with patch("veo_progress.load", side_effect=veo_progress.ProgressUnavailable("offline")):
            result = self.library.browse("Winchmore_Hill")
            self.assertEqual(result["progress_error"], "offline")
            self.assertEqual(result["folders"][0]["path"], path)
            self.assertNotIn("progress", result["folders"][0])

    def test_tags_require_a_real_library_folder_and_valid_status(self):
        (self.root / "outside").symlink_to(self.base, target_is_directory=True)
        (self.root / "match.mp4").touch()
        with patch("veo_progress.connection") as connect:
            for path in ("", "..", "outside", "match.mp4", "missing"):
                with self.assertRaises(ValueError):
                    self.library.set_progress(path, "finished")
            with self.assertRaises(ValueError):
                self.library.set_progress("Winchmore_Hill/Week 2 & 3", "invalid")
            connect.assert_not_called()

    def test_postgres_folder_tags(self):
        # A temporary table confines this test to one connection, even on a live installation.
        with ExitStack() as stack:
            try:
                db = stack.enter_context(veo_progress.connection())
            except veo_progress.ProgressUnavailable:
                self.skipTest("Local Touchline database is unavailable")
            if not db.execute("SELECT to_regclass('public.folder_progress')").fetchone()[0]:
                self.skipTest("Run touchline.sql to set up folder tags")
            db.execute("CREATE TEMP TABLE folder_progress (LIKE public.folder_progress INCLUDING ALL)")
            path = str(self.match.relative_to(self.root))
            with patch("veo_progress.connection", return_value=nullcontext(db)):
                for status in ("started", "finished", "not_started"):
                    self.library.set_progress(path, status)
                    result = Library(self.root).browse("Winchmore_Hill")
                    self.assertEqual(result["folders"][0]["progress"], status)
                    self.assertEqual(veo_progress.load(self.base, [path]), {})
                self.assertEqual(veo_progress.load(self.root, [path]), {})

    def test_cached_game_and_independent_player_tabs(self):
        movie = test_veo.VeoTest.sample_match(self.match)
        path = str(movie.relative_to(self.root))
        game = self.library.game(path)
        self.assertIs(game, self.library.game(path))
        self.assertGreater(game.summary()["eta"], 0)
        with patch("veo_pitch.wide_detections", return_value=([], [])) as detect:
            game.analyse()
            self.assertEqual(detect.call_count, 20)
            self.assertEqual(game.summary()["percent"], 100)
            self.assertEqual(game.summary()["eta"], 0)
            self.library.remember(game)
            reopened = Library(self.root)
            self.assertTrue(reopened.game(path).summary()["complete"])
            reopened.game(path).analyse()
            self.assertEqual(detect.call_count, 20)
            self.assertEqual(reopened.recent_games()[0]["path"], path)
        first = game.add_player({"name": "First", "number": "18"})
        second = game.add_player({"name": "Second", "number": "16"})
        game.request("mark", dict(t=3, key=game.key, id=first), first)
        self.assertEqual(game.snapshot(first)["active"]["events"][0]["t"], 3)
        self.assertEqual(game.snapshot(second)["active"]["events"], [])
        with self.assertRaises(ValueError):
            game.request("mark", dict(t=7, key=game.key, id=first), second)
        self.assertEqual(len(game.overview()["players"]), 2)
        self.assertEqual(game.overview()["players"][0]["number"], "18")
        self.assertEqual(game.overview()["lineup"], dict(formation="4-4-2", spots={}))
        placed = game.set_lineup(dict(formation="4-3-3", spots={first: [0.06, 0.5], second: [0.5, 1]}))
        self.assertEqual(placed["lineup"], dict(formation="4-3-3", spots={first: [0.06, 0.5], second: [0.5, 1]}))
        for bad in (
            dict(formation="2-2", spots={}),
            dict(formation="4-4-2", spots={"nobody": [0.5, 0.5]}),
            dict(formation="4-4-2", spots={first: [1.2, 0.5]}),
            dict(formation="4-4-2", spots={first: [0.5]}),
        ):
            with self.assertRaises(ValueError):
                game.set_lineup(bad)
        self.assertEqual(game.overview()["lineup"]["formation"], "4-3-3")
        replacement = self.match / "test-copy.mp4"
        shutil.copyfile(movie, replacement)
        other = self.library.game(str(replacement.relative_to(self.root)))
        self.assertEqual(other.overview()["players"], [])
        movie.touch()
        with self.assertRaises(ValueError):
            self.library.by_key(game.key)

    def test_remove_and_restore_player_without_reimporting_or_losing_reviews(self):
        movie = test_veo.VeoTest.sample_match(self.match)
        path = str(movie.relative_to(self.root))
        game = self.library.game(path)
        game.prepare()
        first = game.add_player({"name": "Defender", "number": "6"})
        second = game.add_player({"name": "Forward", "number": "6"})
        game.request("mark", dict(t=3, key=game.key, id=first), first)
        before = game.snapshot(first)["active"]
        game.set_player_removed(first, removed=True)
        game = Library(self.root).game(path)
        self.assertEqual(game.overview()["removed_players"][0]["id"], first)
        self.assertEqual(game.active["id"], second)
        self.assertEqual([p["id"] for p in game.snapshot()["players"]], [second])
        self.assertEqual(game.summary()["players"], 1)
        self.assertIn(first, game.profiles.records)
        with self.assertRaises(ValueError):
            game.request("mark", dict(t=6, key=game.key, id=first), first)
        with patch.object(game, "save") as save:
            game.set_player_removed(first, removed=True)
            save.assert_not_called()
        self.assertEqual(game.active["id"], second)
        self.assertEqual(len(game.overview()["removed_players"]), 1)
        game.set_player_removed(second, removed=True)
        self.assertIsNone(game.active)
        self.assertEqual(game.overview()["players"], [])
        game = Library(self.root).game(path)
        game.set_player_removed(first, removed=False)
        game.set_player_removed(second, removed=False)
        self.assertEqual(game.active["id"], first)
        self.assertEqual(game.snapshot(first)["active"], before)
        self.assertEqual(game.overview()["removed_players"], [])
        game.set_player_removed(first, removed=True)
        self.assertEqual(game.active["id"], second)

    def test_roster_change_failure_keeps_original_player(self):
        movie = test_veo.VeoTest.sample_match(self.match)
        game = self.library.game(str(movie.relative_to(self.root)))
        game.prepare()
        uid = game.add_player({"name": "Test"})
        with game.clip_lock, self.assertRaises(ValueError):
            game.set_player_removed(uid, removed=True)
        with patch.object(game, "save", side_effect=OSError), self.assertRaises(OSError):
            game.set_player_removed(uid, removed=True)
        self.assertEqual(game.active["id"], uid)
        self.assertEqual(game.overview()["removed_players"], [])

    def test_first_editor_scan_is_idempotent_and_stop_survives_reopening(self):
        movie = test_veo.VeoTest.sample_match(self.match)
        path = str(movie.relative_to(self.root))
        game = self.library.game(path)
        with patch("veo_pitch.wide_detections", return_value=([], [])):
            game.analyse()
        empty = game.add_player(dict(name="No views", number="9"))
        self.assertFalse(game.ensure_touches(empty)["busy"])
        game.readings = [dict(t=2, x=60, y=30, box=[40, 10, 40, 65], kit="Purple", index=8, number="18")]
        with patch("veo_shirts.number_at", return_value=None):
            uid = game.add_player(dict(index=8, name="Player", number="18"))
        self.assertTrue(game.snapshot(uid)["needs_touch_search"])
        self.assertFalse(game.busy)
        with game.worker:
            opening = game.ensure_touches(uid)
            self.assertEqual(opening["scanning_player"], uid)
            self.assertEqual(game.ensure_touches(uid)["version"], opening["version"])
            game.request("stop", {}, uid)
        self.wait_for_game(game)
        reopened = Library(self.root).game(path)
        self.assertFalse(reopened.ensure_touches(uid)["busy"])
        with patch("veo_pitch.search", return_value=[]):
            reopened.request("scan-match", dict(key=game.key, id=uid), uid)
            self.wait_for_game(reopened)
        self.assertEqual(reopened.person(uid)["touch_scan"], "complete")
        self.assertFalse(Library(self.root).game(path).ensure_touches(uid)["busy"])

    def test_cancel_waiting_game_and_resume(self):
        source = test_veo.VeoTest.sample_match(self.match)
        game = self.library.game(str(source.relative_to(self.root)))
        with self.library.worker:
            game.begin()
            self.assertTrue(game.busy)
            game.request("stop", {})
            self.wait_for_game(game)
            self.assertFalse(game.summary()["ready"])
        with patch("veo_pitch.wide_detections", return_value=([], [])):
            game.begin()
            self.wait_for_game(game)
        self.assertTrue(game.summary()["complete"])

    def wait_for_game(self, game):
        for _ in range(250):
            if not game.busy:
                break
            time.sleep(0.02)
        self.assertFalse(game.busy)
        self.assertEqual(game.error, "")

    def test_legacy_video_transcodes_only_in_cache(self):
        source = self.match / "Legacy.avi"
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                "testsrc2=size=320x200:rate=10:duration=2",
                "-c:v",
                "mpeg4",
                str(source),
            ],
            check=True,
        )
        original = source.read_bytes()
        game = self.library.game(str(source.relative_to(self.root)))
        with patch("veo_pitch.wide_detections", return_value=([], [])):
            game.analyse()
        self.assertTrue(game.summary()["complete"])
        self.assertFalse(game.copy_video)
        self.assertTrue(game.preview.is_file())
        self.assertEqual(source.read_bytes(), original)
        self.assertEqual(list(self.match.iterdir()), [source])

    def test_lineup_needs_distinct_early_readings_on_one_team(self):
        def reading(t, n, kit="Purple"):
            return dict(t=t, kit=kit, number=str(n), quality=1.1)

        rows = [reading(t, n) for t in (45, 74) for n in range(2, 15)]
        rows += [
            reading(10, 25),
            reading(60, 18, "Red"),
            reading(78, 18, "Red"),
            reading(1900, 19),
            reading(2000, 19),
        ]
        results = veo_lineup.shortlist(rows, "Purple", 0)
        self.assertEqual(len(results), 11)
        self.assertTrue(all(a["kit"] == "Purple" and a["number"] not in ("19", "25") for a in results))
        self.assertEqual([a["number"] for a in veo_lineup.shortlist(rows, "Purple", 1800)], ["19"])
        self.assertEqual(veo_lineup.shortlist(rows, "Red", 600), [])

    def test_confirm_back_view_and_reopen_its_profile(self):
        source = test_veo.VeoTest.sample_match(self.match)
        game = self.library.game(str(source.relative_to(self.root)))
        game.prepare()
        game.readings = [dict(t=2, x=60, y=30, box=[40, 10, 40, 65], kit="Purple", index=8, number="18")]
        with patch("veo_shirts.number_at", return_value=None):
            uid = game.add_player(dict(index=8, name="A player", number="16"))
        self.assertEqual(game.person(uid)["reference"]["t"], 2)
        self.assertEqual(game.overview()["players"][0]["kit"], "Purple")
        with self.assertRaises(ValueError):
            game.add_player(dict(index=8, name="Duplicate", number="16"))
        self.assertEqual(len(game.profiles.get(game.person(uid))["views"]), 1)
        self.assertEqual(game.overview()["players"][0]["number"], "16")

    def test_local_routes(self):
        movie = test_veo.VeoTest.sample_match(self.match)
        path = str(movie.relative_to(self.root))
        server = ThreadingHTTPServer(("127.0.0.1", 0), Local)
        server.session = None
        server.library = self.library
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever, daemon=True).start()

        def call(route, body=None, origin=None):
            connection = HTTPConnection("127.0.0.1", server.server_port, timeout=4)
            headers = {"Content-Type": "application/json"}
            if origin:
                headers["Origin"] = origin
            connection.request(
                "GET" if body is None else "POST",
                route,
                json.dumps(body) if body is not None else None,
                headers,
            )
            response = connection.getresponse()
            payload = response.read()
            connection.close()
            return response.status, payload

        self.assertEqual(call("/")[0], 404)  # Pages belong to Next.js.
        code, listing = call("/api/folder")
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(listing)["folders"][0]["club"], "Winchmore Hill")
        self.assertEqual(call("/api/folder?path=..%2F")[0], 404)
        origin = f"http://127.0.0.1:{server.server_port}"
        clips = "/api/football-clips"
        payload = dict(path=path, action="file-highlights-plain")
        self.assertEqual(call(clips, payload, "http://other")[0], 403)
        self.assertEqual(call(clips, dict(payload, action="unknown"), origin)[0], 400)
        self.assertEqual(call(clips, dict(payload, edition="unknown"), origin)[0], 400)
        with patch.object(self.library.clips, "launch", return_value={"running": True}) as launch:
            code, response = call(clips, payload, origin)
            self.assertEqual(code, 200)
            self.assertTrue(json.loads(response)["running"])
            launch.assert_called_once_with(self.library, path, "file-highlights-plain", "both")
            code, _ = call(clips, dict(payload, edition="goals"), origin)
            self.assertEqual(code, 200)
            launch.assert_called_with(self.library, path, "file-highlights-plain", "goals")
        self.assertEqual(call(clips + "?path=..%2F")[0], 404)
        tag = {"path": str(self.match.relative_to(self.root)), "progress": "started"}
        with patch("veo_progress.save") as save:
            self.assertEqual(call("/api/folder-progress", tag, "http://other")[0], 403)
            code, payload = call("/api/folder-progress", tag, origin)
            self.assertEqual(code, 200)
            self.assertEqual(json.loads(payload), tag)
            save.assert_called_once_with(self.root, tag["path"], "started")
            save.side_effect = veo_progress.ProgressUnavailable("offline")
            self.assertEqual(call("/api/folder-progress", tag, origin)[0], 503)
        code, payload = call("/api/game?" + urlencode({"path": path}))
        self.assertEqual(code, 200)
        key = json.loads(payload)["key"]
        self.assertFalse(json.loads(payload)["busy"])
        self.assertEqual(call("/api/analyse", {"path": path}, "http://other")[0], 403)
        route = f"/g/{key}/game"
        reveal = route + "/open-in-nemo"
        with patch("veo_actions.subprocess.run") as run:
            self.assertEqual(call(reveal)[0], 404)
            self.assertEqual(call(reveal, {}, "http://other")[0], 403)
            run.assert_not_called()
            code, result = call(reveal, {"path": "/tmp/other.mp4"}, origin)
            self.assertEqual(code, 200)
            self.assertTrue(json.loads(result)["opened"])
            run.assert_called_once()
            args = run.call_args.args[0]
            self.assertIn("org.Nemo", args)
            self.assertIn("org.freedesktop.FileManager1.ShowItems", args)
            self.assertEqual(json.loads(args[-2]), [movie.as_uri()])
            run.side_effect = subprocess.TimeoutExpired("gdbus", 5)
            code, result = call(reveal, {}, origin)
            self.assertEqual(code, 400)
            self.assertIn("Nemo", json.loads(result)["error"])
        self.assertEqual(call(route + "/prepare", {}, "http://other")[0], 403)
        with patch("veo_shirts.build_index") as scan:
            self.assertEqual(call(route + "/prepare", {}, origin)[0], 200)
            game = self.library.by_key(key)
            self.wait_for_game(game)
            self.assertTrue(game.preview.is_file())
            self.assertFalse(game.overview()["complete"])
            self.assertEqual(call(route + "/prepare", {}, origin)[0], 200)
            self.assertFalse(game.busy)
            scan.assert_not_called()
        with patch("veo_pitch.wide_detections", return_value=([], [])):
            self.assertEqual(
                call("/api/analyse", {"path": path}, f"http://127.0.0.1:{server.server_port}")[0], 200
            )
            self.wait_for_game(self.library.by_key(key))
        self.assertTrue(json.loads(call(route + "/overview")[1])["complete"])
        self.assertEqual(call(route + "/media")[0], 200)
        self.assertEqual(call("/g/0000000000000000/game/overview")[0], 404)
        self.assertEqual(call(route + "/number/-1")[0], 404)
        uid = game.add_player({"name": "Player"})
        profile = f"/g/{key}/{uid}"
        self.assertEqual(call(route + "/remove-player", {"id": uid}, "http://other")[0], 403)
        self.assertEqual(call(route + "/remove-player", {"id": "missing"}, origin)[0], 400)
        self.assertEqual(call(profile + "/state")[0], 200)
        code, payload = call(route + "/remove-player", {"id": uid}, origin)
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(payload)["players"], [])
        version = game.version
        code, repeat = call(route + "/remove-player", {"id": uid}, origin)
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(repeat), json.loads(payload))
        self.assertEqual(game.version, version)
        self.assertEqual(call(profile + "/state")[0], 404)
        self.assertEqual(call(route + "/restore-player", {"id": uid}, origin)[0], 200)
        version = game.version
        code, repeat = call(route + "/restore-player", {"id": uid}, origin)
        self.assertEqual(code, 200)
        self.assertEqual([p["id"] for p in json.loads(repeat)["players"]], [uid])
        self.assertEqual(game.version, version)
        self.assertEqual(call(profile + "/state")[0], 200)

        # The game page can name a suggestion during a scan, while removal stays locked.
        game.readings = [dict(t=2, x=60, y=30, box=[40, 10, 40, 65], kit="Purple", index=8, number="7")]
        with patch.object(game, "busy", True), patch("veo_shirts.number_at", return_value=None):
            form = dict(name="Winger", number="7", index=8, activate=False)
            code, payload = call(route + "/add-player", form, origin)
            self.assertEqual(code, 200, payload)
            added = json.loads(payload)["id"]
            self.assertEqual(game.person(added)["name"], "Winger")
            self.assertEqual(game.active["id"], uid)
            code, payload = call(route + "/remove-player", {"id": uid}, origin)
            self.assertEqual(code, 400)
            self.assertIn("Wait for processing", json.loads(payload)["error"])
            self.assertTrue(game.busy)

"""Exercise the browser clip render path without private recordings."""

import base64
import copy
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import av
import cv2
import numpy as np

from veo_clip import Clip, columns_for, filmstrip, rows_at
from veo_colour import colour_grade
from veo_session import Session, player


class DownloadTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.root = Path(tmp.name)
        cls.movie = cls.root / "week 18.mp4"
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                "color=c=0x26343f:s=320x180:r=12:d=6",
                "-f",
                "lavfi",
                "-i",
                "sine=frequency=220:duration=6",
                "-c:v",
                "libx264",
                "-g",
                "12",
                "-c:a",
                "aac",
                str(cls.movie),
            ],
            check=True,
        )

    def setUp(self):
        p = player("Example / 18")
        self.rows = [dict(t=i / 6, box=[i * 7, 67, 19, 55]) for i in range(6, 31)]
        seed = dict(t=3, x=135, y=85)
        p["runs"] = [dict(seed=seed, rows=self.rows)]
        p["events"] = [dict(t=3, seed=seed, status="skip")]
        self.session = SimpleNamespace(
            path=self.movie,
            library_path=Path(self.movie.name),
            recorded_at="",
            profiles=SimpleNamespace(get=lambda _: {"number": "18"}),
            preview=self.movie,
            w=320,
            h=180,
            duration=6,
            active=p,
            data={"active": p["id"]},
            key="local",
        )
        self.session.time = lambda t: Session.time(self.session, t)

    def clip(self, **changes):
        options = dict(
            t=3, key="local", id=self.session.active["id"], zoom=0, box=False, before=1, after=1
        )
        return Clip(self.session, options | changes)

    def render(self, clip):
        dest = self.root / clip.filename
        with dest.open("w+b") as stream:
            clip.write(stream)
        return dest

    def test_download_identifies_the_game_player_and_action(self):
        self.session.library_path = Path("Winchmore_Hill/2022/Week_18/w18-old-tiffinians.mp4")
        self.session.recorded_at = "2021-09-01T15:00:00Z"
        self.session.active["name"] = "Jamie Hutber"
        self.session.duration = 7200
        self.session.active["events"][0]["t"] = 3979.1085
        # A passage can be centred later, and the scrubber can show a third moment.
        clip = self.clip(t=3980, at=3981, touchTime=3979.1085, clipAction="Completed pass")
        self.assertEqual(
            clip.filename, "winchmore_hill-2022-w18-old-tiffinians-jamie-hutber-no18-01-06-19-completed-pass.mp4"
        )

    def test_camera_name_uses_fixture_and_recording_year_when_needed(self):
        self.session.library_path = Path("Bulletboys/Paradise Park/Season 2/Week 3/S1420001.MP4")
        self.session.recorded_at = "2018-01-04T12:00:00"
        self.session.active["name"] = "José"
        self.session.profiles = SimpleNamespace(get=lambda _: {"number": ""})
        self.assertEqual(
            self.clip().filename,
            "bulletboys-2018-paradise-park-season-2-week-3-s1420001-jose-00-00-03-touch.mp4",
        )
        self.session.library_path = Path("Mayfield/0607/Cup final.mp4")
        self.assertEqual(self.clip(t=2).filename, "mayfield-2006-07-cup-final-jose-00-00-02-clip.mp4")

    def test_action_is_safe_in_a_download_header_and_filename(self):
        self.session.library_path = Path("Club/2022/game.mp4")
        self.session.active["name"] = "Player"
        clip = self.clip(clipAction='Left foot / "Volley!"\r\n')
        self.assertEqual(clip.filename, "club-2022-game-player-no18-00-00-03-left-foot-volley.mp4")
        with self.assertRaises(ValueError):
            self.clip(clipAction=[])

    def test_all_zoom_and_box_combinations_with_sound(self):
        previous = copy.deepcopy(self.session.active)
        for zoom in [0, 25, 50, 75, 100, 150, 235, 400]:
            for box in [False, True]:
                with self.subTest(zoom=zoom, box=box):
                    clip = self.clip(zoom=zoom, box=box)
                    self.assertEqual(clip.cw, round(320 / (1 + zoom / 100)))
                    self.assertEqual(clip.ch, round(180 / (1 + zoom / 100)))
                    self.assertTrue(clip.poster().startswith(b"\xff\xd8"))
                    dest = self.render(clip)
                    with av.open(str(dest)) as movie:
                        self.assertEqual(len(movie.streams.audio), 1)
                        self.assertEqual(movie.streams.audio[0].codec_context.name, "aac")
                        self.assertAlmostEqual(movie.duration / av.time_base, 2, delta=0.12)
                        frames = list(movie.decode(video=0))
                        self.assertEqual(len(frames), 24)
                        im = frames[12].to_ndarray(format="bgr24")
                        self.assertEqual(im.shape, (180, 320, 3))
                        self.assertEqual(bool(np.max(im[:, :, 1]) > 220), box)
        self.assertEqual(previous, self.session.active)

    def test_download_original_video_packets(self):
        dest = self.render(self.clip(colour={"strength": 0, "contrast": 16}))
        with av.open(str(self.movie)) as video:
            source = {bytes(packet) for packet in video.demux(video=0)}
        with av.open(str(dest)) as result:
            packets = [bytes(p) for p in result.demux(video=0) if p.size]
            self.assertEqual(len(packets), 24)
            self.assertTrue(all(p in source for p in packets))

    def test_colour_limits_and_strength(self):
        for settings in ({}, {"brightness": 0}, {"contrast": 16, "strength": 0}):
            self.assertIsNone(colour_grade(settings))
        for settings in ({"strength": 101}, {"contrast": -51}, {"warmth": True},
                         {"cube": "AA=="}, {"cube": "bad!"}, {"unknown": 0}):
            with self.subTest(settings=settings), self.assertRaises(ValueError):
                colour_grade(settings)
        source = np.full((1, 1, 3), 100, dtype=np.uint8)
        full = colour_grade({"brightness": 30})(source)
        half = colour_grade({"brightness": 30, "strength": 50})(source)
        self.assertTrue((source == 100).all())
        self.assertTrue((full > half).all())
        np.testing.assert_allclose(half, (full.astype(float) + source) / 2, atol=1)

    def test_lut_is_visible_in_preview_and_download_before_tracking_overlay(self):
        red = base64.b64encode(bytes((255, 0, 0)) * 8).decode()
        clip = self.clip(colour={"cube": red}, box=True)
        self.assertTrue(clip.filename.endswith("-graded.mp4"))
        poster = cv2.imdecode(np.frombuffer(clip.poster(), np.uint8), cv2.IMREAD_COLOR)
        with av.open(str(self.render(clip))) as movie:
            self.assertEqual(len(movie.streams.audio), 1)
            frame = list(movie.decode(video=0))[12].to_ndarray(format="bgr24")
        for image in (poster, frame):
            np.testing.assert_allclose(image[-5, -5], [0, 0, 255], atol=10)
            self.assertGreater(image[:, :, 1].max(), 200)
        original = cv2.imdecode(np.frombuffer(self.clip().poster(), np.uint8), cv2.IMREAD_COLOR)
        self.assertLess(original[:, :, 2].max(), 100)

    def cameras(self):
        # A 4:3 preview with a different frame rate from the 16:9 match camera.
        path = self.root / "angle.mp4"
        if not path.exists():
            subprocess.run(
                [
                    "ffmpeg", "-v", "error", "-f", "lavfi", "-i",
                    "color=red:s=160x120:r=8:d=0.5[a];color=blue:s=160x120:r=8:d=0.5[b];"
                    "[a][b]concat=n=2:v=1:a=0",
                    "-c:v", "libx264", str(path),
                ],
                check=True,
            )
        player = self.session.active
        player["events"][0].update(cut=[2.5, 3.5], angles=[dict(t=4, reel=False)])
        player["events"].append(dict(t=3.5, cut=[3, 4], angles=[dict(t=7)], seed=None))
        self.session.person = lambda uid: player
        self.session.angle = lambda uid, t, index: Session.angle(self.session, uid, t, index)
        self.session.angle_clip = lambda angle, t, cut: path
        return [dict(t=e["t"], index=0, cut=e["cut"]) for e in player["events"]]

    def test_camera_grades_are_independent(self):
        first, second = self.cameras()
        clip = self.clip(showMatch=False, split=[dict(first, colour={"saturation": -100}), second])
        poster = cv2.imdecode(np.frombuffer(clip.poster(), np.uint8), cv2.IMREAD_COLOR)
        with av.open(str(self.render(clip))) as movie:
            frame = list(movie.decode(video=0))[15].to_ndarray(format="bgr24")
        for image in (poster, frame):
            self.assertLess(np.ptp(image[90, 160]), 10)
            self.assertGreater(image[90, 480, 2], 220)

    def test_split_download_keeps_order_audio_and_independent_camera_clocks(self):
        views = self.cameras()
        clip = self.clip(split=views, passage=True)
        self.assertTrue(clip.filename.endswith("-side-by-side.mp4"))
        poster = cv2.imdecode(np.frombuffer(clip.poster(), np.uint8), cv2.IMREAD_COLOR)
        # Three cameras fill a 2×2 grid in reading order.
        self.assertEqual(poster.shape, (360, 640, 3))
        self.assertEqual([columns_for(n) for n in (1, 2, 3, 4, 5, 6)], [1, 2, 2, 2, 3, 3])
        with av.open(str(self.render(clip))) as movie:
            self.assertEqual(len(movie.streams.audio), 1)
            self.assertAlmostEqual(movie.duration / av.time_base, 2, delta=0.1)
            frames = [f.to_ndarray(format="bgr24") for f in movie.decode(video=0)]
        self.assertEqual(len(frames), 24)
        self.assertEqual(frames[0].shape, poster.shape)
        # The top-right view starts half a second before the bottom-left one.
        for frame in (frames[0], frames[9]):
            self.assertGreater(frame[90, 480, 2], 220)
        for frame in (poster, frames[15]):
            self.assertGreater(frame[90, 480, 0], 220)
            self.assertGreater(frame[270, 160, 2], 220)
            # Ignore colour bleed at the JPEG/MP4 boundary with the adjacent view.
            self.assertLess(frame[188:, 328:].max(), 10)  # unused fourth cell
            self.assertLess(frame[90, 325].max(), 10)  # pillarbox
        self.assertGreater(frames[-1][90, 480, 0], 220)
        self.assertGreater(frames[-1][270, 160, 0], 220)
        self.assertFalse(self.session.active["events"][0]["angles"][0]["reel"])

    def test_two_camera_poster_and_tracking(self):
        views = self.cameras()[:1]
        self.session.active["runs"][0]["seed"]["profile"] = True
        clip = self.clip(split=views, box=None)
        self.assertTrue(clip.box)
        self.assertTrue(clip.split.overlay(3)[1])
        with av.open(str(self.render(clip))) as movie:
            self.assertEqual((movie.streams.video[0].width, movie.streams.video[0].height), (640, 180))
        poster = cv2.imdecode(np.frombuffer(clip.poster(), np.uint8), cv2.IMREAD_COLOR)
        self.assertEqual(poster.shape, (180, 640, 3))
        self.assertGreater(poster[:, :320, 2].max(), 220)
        clean = self.clip(split=views, box=False, zoom=25)
        image = cv2.imdecode(np.frombuffer(clean.poster(), np.uint8), cv2.IMREAD_COLOR)
        self.assertLess(image[:, :320].max(), 110)
        self.assertGreater(image[90, 480, 0], 220)

    def test_invalid_or_stale_split_never_silently_saves_one_camera(self):
        first = self.cameras()[0]
        for views in ([], [first, first], [dict(first, index=2)], [dict(first, cut=[1, 4])]):
            with self.subTest(views=views), self.assertRaises(ValueError):
                self.clip(split=views)

    def test_camera_switched_on_by_hand_joins_the_grid(self):
        first = self.cameras()[0]
        asked = []

        def camera_angle(uid, t, index):
            asked.append((t, index))
            return dict(file="wide.mov", label="Wide", t=4.0004, reel=False)

        self.session.camera_angle = camera_angle
        views = [first, dict(t=first["t"], index=3, cut=[2.5, 3.5], extra=True)]
        clip = self.clip(split=views)
        self.assertEqual(asked, [(first["t"], 3)])
        self.assertEqual(clip.split.size, (640, 360))
        with self.assertRaises(ValueError):
            self.clip(split=[dict(views[1], cut=[2.6, 3.5])])

    def test_four_alternates_without_match_keep_grid_order_and_sound(self):
        first, second = self.cameras()
        self.session.camera_angle = lambda uid, t, index: dict(t=5)
        views = [first, second, dict(second, extra=True), dict(first, extra=True)]
        clip = self.clip(showMatch=False, split=views, box=None)
        self.assertFalse(clip.tracked)
        poster = cv2.imdecode(np.frombuffer(clip.poster(), np.uint8), cv2.IMREAD_COLOR)
        with av.open(str(self.render(clip))) as movie:
            self.assertEqual(len(movie.streams.audio), 1)
            frames = list(movie.decode(video=0))
        # At t=3 the first preview has just turned blue. The second is still red.
        for im in (poster, frames[12].to_ndarray(format="bgr24")):
            self.assertEqual(im.shape, (360, 640, 3))
            self.assertGreater(im[90, 160, 0], 220)
            self.assertGreater(im[90, 480, 2], 220)
            self.assertGreater(im[270, 160, 2], 220)
            self.assertGreater(im[270, 480, 0], 220)
        with self.assertRaises(ValueError):
            self.clip(showMatch=True, split=views)

    def test_one_alternate_only_and_trims_hold_edge_frames(self):
        first, second = self.cameras()
        solo = self.clip(showMatch=False, split=[first])
        self.assertTrue(solo.filename.endswith("-camera.mp4"))
        with av.open(str(self.render(solo))) as movie:
            frames = [f.to_ndarray(format="bgr24") for f in movie.decode(video=0)]
        self.assertEqual(frames[0].shape, (180, 320, 3))
        self.assertGreater(frames[0][90, 160, 2], 220)
        self.assertGreater(frames[-1][90, 160, 0], 220)
        views = [dict(first, range=[3, 3.5]), dict(second, range=[3, 3.25])]
        trimmed = self.clip(showMatch=False, split=views)
        with av.open(str(self.render(trimmed))) as movie:
            frames = [f.to_ndarray(format="bgr24") for f in movie.decode(video=0)]
        self.assertEqual(len(frames), 24)
        self.assertGreater(frames[0][90, 160, 0], 220)
        self.assertGreater(frames[-1][90, 480, 2], 220)

    def test_per_camera_zoom_and_shirt_pick_are_local_to_one_pane(self):
        first, second = self.cameras()
        views = [dict(first, point=[0.5, 0.5], zoom=100), second]
        clip = self.clip(showMatch=False, split=views)
        row = dict(t=0.5, box=[70, 40, 20, 40])
        with patch("veo_clip.camera_track", return_value=[row]) as tracker:
            poster = cv2.imdecode(np.frombuffer(clip.poster(), np.uint8), cv2.IMREAD_COLOR)
            with av.open(str(self.render(clip))) as movie:
                frame = list(movie.decode(video=0))[12].to_ndarray(format="bgr24")
        self.assertEqual(tracker.call_args.args[1:4], (0.5, 80, 60))
        for picture in (poster, frame):
            # The 20px box zooms to 60px plus padding in the 240px wide picture.
            edges = np.flatnonzero(picture[90, :320, 1] > 200)
            self.assertAlmostEqual(edges[-1] - edges[0], 68, delta=4)
            self.assertLess(picture[:, 320:, 1].max(), 100)

    def test_match_trim_holds_the_box_while_another_angle_continues(self):
        first = self.cameras()[0]
        clip = self.clip(split=[first], matchRange=[2.75, 3.25], box=True)
        with av.open(str(self.render(clip))) as movie:
            frames = [f.to_ndarray(format="bgr24") for f in movie.decode(video=0)]

        def left(i):
            return np.flatnonzero(frames[i][90, :320, 1] > 200)[0]

        self.assertAlmostEqual(int(left(0)), int(left(9)), delta=1)
        self.assertAlmostEqual(int(left(14)), int(left(-1)), delta=1)
        self.assertGreater(left(-1), left(0))
        self.assertGreater(frames[0][90, 480, 2], 220)
        self.assertGreater(frames[-1][90, 480, 0], 220)

    def test_dragged_match_framing_overrides_follow_until_reset(self):
        automatic = self.clip(zoom=100, box=True)
        self.assertNotEqual(automatic.origin(2), automatic.origin(4))
        manual = self.clip(zoom=100, box=True, pan=[1, 0])
        self.assertEqual(manual.origin(2), (160, 0))
        self.assertEqual(manual.origin(4), (160, 0))
        poster = cv2.imdecode(np.frombuffer(manual.poster(), np.uint8), cv2.IMREAD_COLOR)
        self.assertEqual(manual.framing, [(0.75, 0.25, 1, 1)])
        # When dragged away from the player, the name should leave the frame too.
        self.assertLess(poster[:, :, 1].max(), 120)
        self.assertEqual(self.clip(zoom=100, pan=None).origin(2), automatic.origin(2))

    def test_dragged_alternate_framing_matches_mp4_with_letterboxing(self):
        first, second = self.cameras()
        path = self.root / "quadrants.mp4"
        subprocess.run(
            [
                "ffmpeg", "-v", "error", "-f", "lavfi", "-i",
                "color=black:s=160x120:r=8:d=1,drawbox=0:60:80:60:red:fill,"
                "drawbox=80:0:80:60:blue:fill", "-c:v", "libx264", str(path),
            ],
            check=True,
        )
        self.session.angle_clip = lambda angle, t, cut: path
        views = [dict(first, zoom=100, pan=[0.25, 0.75]), dict(second, zoom=100, pan=[0.75, 0.25])]
        clip = self.clip(showMatch=False, split=views)
        poster = cv2.imdecode(np.frombuffer(clip.poster(), np.uint8), cv2.IMREAD_COLOR)
        self.assertEqual(clip.framing, [(0.25, 0.75, 0.75, 1), (0.75, 0.25, 0.75, 1)])
        with av.open(str(self.render(clip))) as movie:
            frames = [f.to_ndarray(format="bgr24") for f in movie.decode(video=0)]
        for image in (poster, frames[0], frames[-1]):
            self.assertGreater(image[8:-8, 48:272, 2].mean(), 235)
            self.assertGreater(image[8:-8, 368:592, 0].mean(), 235)
            self.assertLess(image[:, :32].max(), 12)

    def test_invalid_camera_controls(self):
        first = self.cameras()[0]
        for changes in (
            dict(showMatch=False),
            dict(showMatch="off", split=[first]),
            dict(split=[dict(first, zoom=47)]),
            dict(pan=[1, -1]),
            dict(pan=[True, 0.5]),
            dict(split=[dict(first, pan=[0.5])]),
            dict(split=[dict(first, pan=[0, 1.1])]),
            dict(split=[dict(first, point=[-1, 0])]),
            dict(split=[dict(first, range=[2, 4.1])]),
            dict(split=[first], matchRange=[3.4, 3]),
        ):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.clip(**changes)

    def test_filmstrip_and_fractional_trim(self):
        data = filmstrip(self.movie, 0, 6)
        frames = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
        self.assertEqual(frames.shape, (108, 192 * 12, 3))
        clip = self.clip(zoom=25, before=1.25, after=0.5)
        self.assertEqual((clip.start, clip.end), (1.75, 3.5))
        with av.open(str(self.render(clip))) as result:
            self.assertEqual(len(list(result.decode(video=0))), 21)

    def test_first_and_last_seconds(self):
        for t in (0, 5.98):
            for zoom in (0, 50):
                with self.subTest(t=t, zoom=zoom):
                    clip = self.clip(t=t, zoom=zoom)
                    with av.open(str(self.render(clip))) as movie:
                        # The final cut starts at 4.98 s, or the keyframe at 4 s for stream copy.
                        expected = 2 if t and not zoom else 1
                        self.assertAlmostEqual(movie.duration / av.time_base, expected, delta=0.15)
                        self.assertGreaterEqual(len(list(movie.decode(video=0))), 12)

    def test_track_interpolation_and_gaps(self):
        clip = self.clip(zoom=75, box=True)
        self.assertLess(clip.origin(2)[0], clip.origin(4)[0])
        self.assertAlmostEqual(clip.at(2.25)[0], 94.5)
        self.assertIsNone(clip.at(5.5))
        self.assertEqual(clip.origin(6), clip.origin(5.5))
        self.assertFalse(self.clip(t=0).tracked)
        with self.assertRaisesRegex(ValueError, "Track"):
            self.clip(t=0, box=True)
        self.assertEqual(self.clip(t=0, zoom=50, point=[0, 0]).origin(0), (0, 0))
        self.assertFalse(self.clip(zoom=25, point=[300, 170]).tracked)
        self.rows[:] = [self.rows[0], self.rows[-1]]
        self.assertIsNone(self.clip().at(3))

    def test_selected_event_precedes_unrelated_run(self):
        p = self.session.active
        p["runs"].append(dict(seed=dict(t=2), rows=[dict(t=2), dict(t=4)]))
        self.assertIs(rows_at(p, 3), self.rows)
        self.assertIs(rows_at(p, 2.5), p["runs"][-1]["rows"])

    def test_long_download_requires_continuous_overlapping_cuts(self):
        self.session.duration = 120
        self.session.active["events"] = [dict(t=t, seed=None) for t in range(10, 71, 5)]
        request = dict(t=39.5, before=33.5, after=33.5)
        with self.assertRaises(ValueError):
            self.clip(**request)
        clip = self.clip(**request, passage=True)
        self.assertEqual((clip.start, clip.end), (6, 73))
        self.session.active["events"].pop(5)
        with self.assertRaises(ValueError):
            self.clip(**request, passage=True)

    def test_preview_can_show_another_moment_of_the_clip(self):
        same = self.clip().poster()
        self.assertEqual(self.clip(at=3).poster(), same)
        self.assertTrue(self.clip(at=2.2).poster().startswith(b"\xff\xd8"))
        self.assertEqual(self.clip(at=2.2).start, self.clip().start)

    def test_invalid_choices(self):
        for kwargs in [
            dict(at=-1),
            dict(at=float("nan")),
            dict(at="3"),
            dict(zoom=405),
            dict(zoom=47),
            dict(zoom=-5),
            dict(zoom=0.0),
            dict(before=-1),
            dict(before=float("nan")),
            dict(before=0.05, after=0),
            dict(after=31),
            dict(t=float("nan")),
            dict(before=0, after=0),
            dict(point=[10000, 2]),
            dict(box=1),
            dict(key="wrong"),
        ]:
            with self.subTest(**kwargs), self.assertRaises(ValueError):
                self.clip(**kwargs)


if __name__ == "__main__":
    unittest.main()

"""Exercise the browser clip render path without private recordings."""

import copy
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import av
import cv2
import numpy as np

from veo_clip import Clip, filmstrip, rows_at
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

    def test_all_zoom_and_box_combinations_with_sound(self):
        previous = copy.deepcopy(self.session.active)
        for zoom in [0, 25, 50, 75, 100, 150]:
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
        dest = self.render(self.clip())
        with av.open(str(self.movie)) as video:
            source = {bytes(packet) for packet in video.demux(video=0)}
        with av.open(str(dest)) as result:
            packets = [bytes(p) for p in result.demux(video=0) if p.size]
            self.assertEqual(len(packets), 24)
            self.assertTrue(all(p in source for p in packets))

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

    def test_invalid_choices(self):
        for kwargs in [
            dict(zoom=30),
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

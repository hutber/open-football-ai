"""Linking touches to other synchronized cameras, without a match or a detector."""

import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import av

import veo_angles
from veo_reel import export, with_angles

HEADER = "Camera,File,Same view as,Alignment,Estimated ranges (file → reference)\n"
TEN = "00:00:00.0 – 00:10:00.0  →  00:05:00.0 – 00:15:00.0\n"


def movie(path, seconds, size="320x180", sound=True):
    cmd = ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc=s={size}:r=30:d={seconds}"]
    if sound:
        cmd += ["-f", "lavfi", "-i", f"sine=d={seconds}"]
    subprocess.run(cmd + ["-c:v", "libx264", "-g", "30", "-pix_fmt", "yuv420p", str(path)], check=True)


class AnglesTest(unittest.TestCase):
    def folder(self, rows):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        (root / "Clips").mkdir()
        (root / "Clips" / "Camera timings.csv").write_text(HEADER + rows, encoding="utf-8-sig")
        for name in ("veo.mp4", "Right Left.mp4", "copy.mp4"):
            (root / name).touch()
        return root

    def test_maps_a_touch_through_the_reference_clock(self):
        root = self.folder(
            "veo,veo.mp4,,Reference,00:00:00.0 – 01:00:00.0  →  00:00:00.0 – 01:00:00.0\n"
            "Right Left,Right Left.mp4,,Matched,"
            "00:00:00.0 – 00:10:00.0  →  00:05:00.0 – 00:15:00.0 | bad | "
            "00:20:00.0 – 00:30:00.0  →  00:40:00.0 – 00:50:00.0\n"
            "Copy,copy.mp4,Right Left.mp4,Matched,"
            + TEN
            + "Gone,gone.mp4,,Matched,"
            + TEN
            + "Away,../veo.mp4,,Matched,"
            + TEN
        )
        stamp, mine, views = veo_angles.cameras(root / "veo.mp4")
        self.assertTrue(stamp)
        self.assertEqual([(v.label, v.position) for v in views], [("Right Left", "Goal end")])
        self.assertEqual(veo_angles.locate(mine, views[0], 360), 60)
        self.assertEqual(veo_angles.locate(mine, views[0], 2460), 1260)
        self.assertIsNone(veo_angles.locate(mine, views[0], 1200))
        for a, b, c, d in veo_angles.coverage(mine, views[0]):
            self.assertAlmostEqual(veo_angles.locate(mine, views[0], a), c, places=2)
            self.assertAlmostEqual(veo_angles.locate(mine, views[0], (a + b) / 2), (c + d) / 2, places=2)
        self.assertTrue(veo_angles.coverage(mine, views[0]))
        whole = ((0.0, float("inf"), 0.0, float("inf")),)
        late = veo_angles.View(root / "copy.mp4", "Late", "", ((0, 50, 100, 150), (60, 80, 200, 220)))
        self.assertEqual(veo_angles.coverage(whole, late), [[100, 150, 0, 50], [200, 220, 60, 80]])
        # A second container of the goal camera is never an angle on itself.
        self.assertEqual([v.label for v in veo_angles.cameras(root / "copy.mp4")[2]], ["veo"])
        self.assertEqual(veo_angles.cameras(root / "other.mp4")[1:], ((), []))

    def test_overlapping_sections_link_nothing(self):
        spans = ((0, 100, 0, 100), (200, 300, 50, 150))
        self.assertIsNone(veo_angles.convert(spans, 75, to_reference=False))
        self.assertEqual(veo_angles.convert(spans, 25, to_reference=False), 25)

    def test_only_a_close_player_on_the_ball_counts(self):
        near, far = (100, 100, 60, 240, 0.9), (800, 20, 12, 40, 0.9)
        ball = [(150, 330, 30, 0.3)]
        self.assertAlmostEqual(veo_angles.closeness([near, far], ball, 1080), 240 / 1080)
        # The ball is at the distant player, or too far from anyone, or is really a head.
        self.assertLess(veo_angles.closeness([near, far], [(806, 58, 5, 0.3)], 1080), veo_angles.CLOSE)
        self.assertEqual(veo_angles.closeness([near], [(500, 330, 30, 0.3)], 1080), 0)
        self.assertEqual(veo_angles.closeness([near], [(130, 110, 30, 0.3)], 1080), 0)

    def test_links_best_view_first_and_checks_the_file_on_use(self):
        root = self.folder(
            "veo,veo.mp4,,Reference,00:00:00.0 – 01:00:00.0  →  00:00:00.0 – 01:00:00.0\n"
            "Right Left,Right Left.mp4,,Matched," + TEN + "Copy,copy.mp4,,Matched," + TEN
        )
        scores = {"Right Left.mp4": 0.2, "copy.mp4": 0.4}
        with patch.object(veo_angles, "score", lambda path, when: scores[path.name]):
            _, found = veo_angles.link(root / "veo.mp4", 360)
            self.assertEqual(
                [(a["file"], a["t"], a["reel"]) for a in found],
                [("copy.mp4", 60.0, True), ("Right Left.mp4", 60.0, True)],
            )
            scores["copy.mp4"] = 0.05
            again = veo_angles.link(root / "veo.mp4", 360)[1]
            self.assertEqual([a["file"] for a in again], ["Right Left.mp4"])
            self.assertEqual(veo_angles.link(root / "veo.mp4", 30)[1], [])
        self.assertEqual(veo_angles.resolve(root / "veo.mp4", found[0]), root / "copy.mp4")
        with self.assertRaises(ValueError):
            veo_angles.resolve(root / "veo.mp4", dict(file="gone.mp4"))
        self.assertEqual(veo_angles.window(dict(t=60), 360, [356, 363]), (56, 63))
        self.assertEqual(veo_angles.window(dict(t=1), 360, [356, 363]), (0, 4))

    def test_reel_follows_each_passage_with_its_angles(self):
        self.assertEqual(
            with_angles("main", [[0, 5], [10, 15]], [(12, "b", 1, 2), (2, "a", 3, 4)]),
            [("main", 0, 5), ("a", 3, 4), ("main", 10, 15), ("b", 1, 2)],
        )
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        movie(root / "veo.mp4", 12)
        movie(root / "goal.mp4", 6, "640x480", sound=False)
        path = export(
            root / "veo.mp4",
            root / "veo.mp4",
            "Sam",
            [5],
            12,
            angles=[(4.5, root / "goal.mp4", 1, 4)],
            size=(320, 180),
        )
        with av.open(str(path)) as result:
            video = result.streams.video[0]
            self.assertEqual((video.width, video.height), (320, 180))
            self.assertAlmostEqual(float(video.duration * video.time_base), 10, delta=0.2)
            sound = result.streams.audio[0]
            self.assertAlmostEqual(float(sound.duration * sound.time_base), 10, delta=0.3)
        saved = json.loads(path.with_suffix(".json").read_text())
        self.assertEqual(saved["angles"], [dict(after=4.5, file="goal.mp4", clip=[1, 4])])
        self.assertEqual(list(root.glob("Clips/Player highlights/.reel-*")), [])
        clip = veo_angles.clip(root / "goal.mp4", 1, 3, root / "cache")
        self.assertEqual(clip, veo_angles.clip(root / "goal.mp4", 1, 3, root / "cache"))
        with av.open(str(clip)) as result:
            self.assertAlmostEqual(float(result.duration / av.time_base), 2, delta=0.2)

    def test_review_links_shows_and_exports_an_angle(self):
        from veo_session import Session

        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.dict("os.environ", XDG_CACHE_HOME=tmp, XDG_STATE_HOME=tmp),
            patch("veo_shirts.is_veo", return_value=True),
            patch.object(veo_angles, "score", return_value=0.3),
        ):
            root = Path(tmp) / "match"
            (root / "Clips").mkdir(parents=True)
            movie(root / "veo.mp4", 12)
            movie(root / "Right Left.mp4", 12, "640x480")
            (root / "Clips" / "Camera timings.csv").write_text(
                HEADER
                + "veo,veo.mp4,,Reference,00:00:00.0 – 00:00:12.0  →  00:00:00.0 – 00:00:12.0\n"
                + "Right Left,Right Left.mp4,,Matched,"
                + "00:00:00.0 – 00:00:10.0  →  00:00:02.0 – 00:00:12.0\n",
                encoding="utf-8-sig",
            )
            session = Session(root / "veo.mp4")
            session.prepare()
            session.request("new", dict(key=session.key, id=None, name="Sam"))
            p = session.active
            body = dict(key=session.key, id=p["id"])
            session.request("mark", dict(**body, t=6))
            self.assertEqual(session.snapshot()["angles_pending"], 1)
            self.assertEqual(session.link_angles(p), 1)
            data = session.snapshot()
            self.assertEqual((data["angle_cameras"], data["angles_pending"]), (1, 0))
            angle = p["events"][0]["angles"][0]
            self.assertEqual((angle["file"], angle["t"], angle["reel"]), ("Right Left.mp4", 4, True))
            self.assertEqual(session.angle_media(p["id"], "6.0", 0, "jpg")[:2], b"\xff\xd8")
            with av.open(str(session.angle_media(p["id"], "6.0", 0, "mp4"))) as clip:
                self.assertAlmostEqual(float(clip.duration / av.time_base), 7, delta=0.2)
            with self.assertRaises(ValueError):
                session.angle_media(p["id"], "6.0", 1, "jpg")
            session.render(p)
            with av.open(p["outputs"][-1]) as reel:
                self.assertAlmostEqual(float(reel.duration / av.time_base), 14, delta=0.3)
            # Left out of the reel, the export is the original lossless cut again.
            session.request("angle", dict(**body, t=6, index=0, reel=False))
            session.link_angles(p)
            self.assertFalse(Session(root / "veo.mp4").active["events"][0]["angles"][0]["reel"])
            session.render(p)
            saved = json.loads(Path(p["outputs"][-1]).with_suffix(".json").read_text())
            self.assertEqual(saved["angles"], [])


class SoundAlignment(unittest.TestCase):
    def test_saved_alignment_stands_in_for_a_missing_report(self):
        import os

        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, XDG_CACHE_HOME=folder):
            match = Path(folder) / "Week_1"
            match.mkdir()
            source, other = match / "veo.mp4", match / "Week_1Right_Left_merged.mov"
            source.write_bytes(b"a")
            other.write_bytes(b"bb")
            self.assertTrue(veo_angles.needs_sound(source))
            self.assertEqual(veo_angles.cameras(source), (0, (), []))
            saved = veo_angles.sound_file(source)
            saved.parent.mkdir(parents=True)
            saved.write_text(json.dumps([dict(file=other.name, size=2, spans=[[100, 200, 400, 500]])]))
            self.assertFalse(veo_angles.needs_sound(source))
            _, mine, views = veo_angles.cameras(source)
            self.assertEqual([v.label for v in views], ["Right Left"])
            self.assertEqual(veo_angles.locate(mine, views[0], 450), 150)
            self.assertIsNone(veo_angles.locate(mine, views[0], 600))
            # A replaced file no longer matches the saved alignment.
            other.write_bytes(b"ccc")
            self.assertEqual(veo_angles.cameras(source)[2], [])


if __name__ == "__main__":
    unittest.main()

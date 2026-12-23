"""Artificial white nets on a grey field. No personal recordings needed."""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import cv2
import numpy as np

import aerial
import batch
import goal_finder as gf


def pitch(bend=False, drift=0, single=False):
    frame = np.full((270, 480), 90, np.uint8)
    x = 33 + drift
    frame[100:170, x : x + 12] = 235
    if bend:
        cv2.fillConvexPoly(frame, np.array([[x, 110], [x - 8, 121], [x, 135]]), 235)
    if not single:
        frame[100:170, 435 + drift : 447 + drift] = 235
    return frame


class AerialTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        env = patch.dict(os.environ, XDG_CACHE_HOME=work.name, XDG_STATE_HOME=work.name)
        env.start()
        self.addCleanup(env.stop)

    def movie(self, name, *, single=False, indexed=True, grass=True):
        p = self.root / name
        frames = np.stack([pitch(48 <= i < 56, i // 12, single) for i in range(96)])
        frames = np.repeat(frames[..., None], 3, axis=-1)
        if grass:
            frames[frames[..., 0] == 90] = (80, 100, 60)
        subprocess.run(
            [
                "ffmpeg",
                "-nostdin",
                "-v",
                "error",
                "-f",
                "rawvideo",
                "-pix_fmt",
                "rgb24",
                "-s",
                "480x270",
                "-r",
                "12",
                "-i",
                "-",
                "-an",
                "-c:v",
                "libx264",
                "-threads",
                "1",
                "-bf",
                "0",
                "-g",
                "6" if indexed else "60",
                "-pix_fmt",
                "yuv420p",
                str(p),
            ],
            input=frames.tobytes(),
            check=True,
        )
        return p

    def test_auto_and_overrides(self):
        p = Path("football/DJI_1234.MOV")
        camera = gf.Part(p, p, 10, has_audio=True)
        self.assertFalse(aerial.use_drone(camera, "auto"))
        self.assertTrue(aerial.use_drone(camera, "drone"))
        camera.has_audio = False
        self.assertTrue(aerial.use_drone(camera, "auto"))
        self.assertFalse(aerial.use_drone(camera, "wide"))
        camera.source = Path("Drone footage/flight.mp4")
        self.assertTrue(aerial.use_drone(camera, "auto"))
        camera.source = Path("football/match.mp4")
        self.assertFalse(aerial.use_drone(camera, "auto"))

    def test_mirror_and_rotation(self):
        for k, side in enumerate(["left", "bottom", "right", "top"]):
            with self.subTest(side=side):
                rows = []
                for i in range(23):
                    img = np.rot90(pitch(i == 10, i // 3), k)
                    nets = aerial._nets(img, [])
                    self.assertEqual(len(nets), 2)
                    rows.append((i / 2, *nets[side]))
                hits, stable = aerial._peaks(side, rows)
                self.assertIn(5, stable)
                self.assertEqual([h["time"] for h in hits if h["score"] >= 6.5], [5])

    def test_pan_and_cut_are_not_shots(self):
        rows = []
        for i in range(25):
            frame = pitch(i == 11, i % 6 + (16 if i > 10 else -16))
            rows.append((i / 2, *aerial._nets(frame, [])["left"]))
        hits, stable = aerial._peaks("left", rows)
        self.assertNotIn(5.5, stable)
        self.assertFalse([h for h in hits if h["score"] >= 6.5])

    def test_single_net_needs_roi_and_uses_sequential_decode(self):
        p = self.movie("flight.mp4", single=True, indexed=False)
        self.assertEqual(aerial.scan(p, 8, []), ([], 0))
        hits, coverage = aerial.scan(p, 8, [(0, 0, 0.2, 1)])
        self.assertGreater(coverage, 0.65)
        self.assertTrue(any(abs(h["time"] - 4) < 0.75 and h["score"] >= 6.5 for h in hits))

    def test_pale_objects_off_pitch_require_explicit_region(self):
        p = self.movie("street.mp4", grass=False)
        self.assertEqual(aerial.scan(p, 8, []), ([], 0))
        hits, coverage = aerial.scan(p, 8, [(0, 0, 1, 1)])
        self.assertGreater(coverage, 0)
        self.assertTrue(any(h["score"] >= 6.5 for h in hits))

    def test_nemo_exports_candidates_and_reuses_cache(self):
        p = self.movie("DJI_0060.MOV")
        q = self.movie("DJI_0061.MOV", single=True)
        ui = Mock()
        result = batch.run(self.root, False, ui)
        self.assertFalse(result["errors"])
        self.assertEqual(result["counts"], {"Goal candidates": 1})
        self.assertEqual(result["no_view"], [str(q)])
        self.assertEqual(len(list((self.root / "Clips/Goal candidates").glob("*.mp4"))), 1)
        self.assertFalse((self.root / "Clips/Goals").exists())
        (self.root / "decisions.csv").write_text("timeline,seconds,status\n1,4,Goal\n")
        ui.ask.side_effect = ["scan", "skip", "reuse"]
        with patch.object(aerial, "scan", side_effect=AssertionError("uncached")):
            fresh = batch.run(self.root, False, ui)
            self.assertEqual(fresh["counts"], {"Skipped": 1})
            self.assertFalse((self.root / "Clips/Goals").exists())
            again = batch.run(self.root, False, ui)
        self.assertFalse(again["errors"])
        self.assertEqual(again["counts"], {"Goals": 1})
        self.assertTrue(p.exists())

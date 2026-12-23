import tempfile
import unittest
from pathlib import Path

import numpy as np

import veo_ball

STILL = np.array([1, 0, 0, 0, 1, 0], np.float32)


def tall(t, y):
    return 80.0


class Peaks(unittest.TestCase):
    def test_strongest_first_and_the_watermark_corner_is_ignored(self):
        heat = np.zeros((540, 960), np.float32)
        heat[100, 200], heat[300, 400], heat[520, 940] = 0.9, 0.5, 0.95
        heat[101, 200] = 0.6  # the same ball, one pixel away
        np.testing.assert_allclose(veo_ball.peaks(heat), [(401, 201, 0.9), (801, 601, 0.5)], rtol=1e-6)

    def test_weak_peaks_are_left_out(self):
        heat = np.zeros((540, 960), np.float32)
        heat[100, 200] = veo_ball.MINIMUM - 0.01
        self.assertEqual(veo_ball.peaks(heat), [])


class Chain(unittest.TestCase):
    def frames(self, count):
        return np.arange(count) / 30, np.tile(STILL, (count, 1))

    def test_follows_the_moving_ball_past_a_stronger_stray_detection(self):
        times, camera = self.frames(40)
        found = [(f, 100 + 12 * f, 500, 0.5) for f in range(40) if f not in (10, 11)]
        found.append((20, 1500, 300, 0.95))  # one bright thing far away, once
        found = np.array(sorted(found), float)
        path = veo_ball.chain(times, camera, found, tall)
        self.assertTrue(np.isnan(path[10, 0]) and np.isnan(path[11, 0]))
        np.testing.assert_allclose(path[20], (340, 500, 0.5))
        self.assertEqual(int(np.isfinite(path[:, 0]).sum()), 38)

    def test_a_jump_no_ball_could_make_starts_a_new_run(self):
        times, camera = self.frames(30)
        found = [(f, 100 + 5 * f, 500, 0.6) for f in range(15)]
        found += [(f, 1700 + 5 * f, 200, 0.6) for f in range(15, 30)]
        path = veo_ball.chain(times, camera, np.array(found, float), tall)
        # Both runs are kept: the ball went out and another came on.
        self.assertEqual(int(np.isfinite(path[:, 0]).sum()), 30)

    def test_the_camera_swinging_does_not_break_the_run(self):
        times, camera = self.frames(20)
        camera = camera.copy()
        camera[:, 2] = -40  # the picture slides 40 pixels left every frame
        found = np.array([(f, 1500 - 40 * f, 500, 0.5) for f in range(0, 20, 3)], float)
        path = veo_ball.chain(times, camera, found, tall)
        self.assertEqual(int(np.isfinite(path[:, 0]).sum()), 7)

    def test_nothing_found(self):
        times, camera = self.frames(5)
        self.assertTrue(np.isnan(veo_ball.chain(times, camera, np.zeros((0, 4)), tall)).all())


class Stored(unittest.TestCase):
    def test_minutes_are_saved_and_joined_with_one_frame_index(self):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            self.assertEqual(veo_ball.missing_blocks(folder, 100), [0, 60])
            veo_ball.save(folder, 0, [0.0, 0.5], [STILL, STILL], [(1, 10, 20, 0.5)])
            veo_ball.save(folder, 60, [60.0], [STILL], [(0, 30, 40, 0.7)])
            self.assertEqual(veo_ball.missing_blocks(folder, 100), [])
            balls = veo_ball.load(folder, 100)
        np.testing.assert_allclose(balls["times"], [0.0, 0.5, 60.0])
        np.testing.assert_allclose(balls["peaks"], [[1, 10, 20, 0.5], [2, 30, 40, 0.7]], rtol=1e-6)

    def test_no_scan_yet(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertIsNone(veo_ball.load(folder, 100))


class OnScanFrames(unittest.TestCase):
    def test_the_path_is_read_at_the_main_scans_own_frames(self):
        count = 31
        balls = dict(
            times=np.arange(count) / 30,
            camera=np.tile(STILL, (count, 1)),
            peaks=np.array([(f, 100 + 10 * f, 500, 0.5) for f in range(count) if f != 15], float),
        )
        data = dict(times=np.array([0.0, 0.1, 0.5, 1.0]))
        fit = np.tile([80.0, 0.0], (4, 1))
        path = veo_ball.ball_path(balls, data, fit)
        np.testing.assert_allclose(path[1], (130, 500, veo_ball.BALL * 80, 0.5))
        self.assertTrue(np.isnan(path[2, 0]))  # the ball was not found at that instant
        np.testing.assert_allclose(path[3, :2], (400, 500))


if __name__ == "__main__":
    unittest.main()


class LyingStill(unittest.TestCase):
    def test_spare_ball_is_dropped_and_the_moving_ball_kept(self):
        n = 200
        times = np.arange(n) / 30
        # The camera pans 3 px a frame: a thing on the ground slides across the picture.
        camera = np.tile(np.array([1, 0, -3.0, 0, 1, 0], np.float32), (n, 1))
        peaks = []
        for f in range(n):
            peaks.append((f, 1500 - 3.0 * f, 600, 0.9))  # lying on the grass
            peaks.append((f, 300 + 4.0 * f, 500, 0.9))  # rolling
        peaks = np.array(peaks)
        still = veo_ball.lying_still(times, camera, peaks)
        self.assertTrue(still[0::2].all())
        self.assertFalse(still[1::2].any())

    def test_a_ball_that_stops_briefly_is_kept(self):
        n = 200
        times = np.arange(n) / 30
        camera = np.tile(np.array([1, 0, 0, 0, 1, 0], np.float32), (n, 1))
        x = np.where(np.arange(n) < 100, 300 + 5.0 * np.arange(n), 800)
        x = np.where(np.arange(n) > 130, 800 + 5.0 * (np.arange(n) - 130), x)
        peaks = np.c_[np.arange(n), x, np.full(n, 500), np.full(n, 0.9)]
        self.assertFalse(veo_ball.lying_still(times, camera, peaks).any())

    def test_nothing_found(self):
        self.assertEqual(len(veo_ball.lying_still(np.arange(3) / 30, np.zeros((3, 6)), np.zeros((0, 4)))), 0)

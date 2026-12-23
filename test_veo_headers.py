import unittest

import cv2
import numpy as np

import veo_ball
import veo_events


def flight(start, velocity, times, drop=0.0):
    """Sightings of a ball in pixels: constant velocity, plus a fall if wanted."""
    return [(t, np.array(start, float) + np.array(velocity, float) * t + np.array([0, drop * t * t])) for t in times]


class Kink(unittest.TestCase):
    tall = 80.0

    def test_header_turning_a_cross_upwards(self):
        before = flight((0, 300), (450, 140), (0.0, 0.1, 0.2))
        after = [(0.3 + t, p) for t, p in flight((140, 345), (400, -60), (0.0, 0.1, 0.2, 0.3))]
        self.assertGreater(veo_events.kink(before, after, self.tall), veo_events.TURNED)

    def test_free_flight_is_not_a_touch(self):
        # 5.4 body heights a second squared is 432 px/s² here: half of it per t².
        every = flight((0, 300), (450, -100), (0.0, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6), drop=216)
        turn = veo_events.kink(every[:3], every[3:], self.tall)
        self.assertLess(turn, 0.3)
        self.assertLess(veo_events.deflection(every[:3], every[3:], self.tall, flying=True), 0.3)

    def test_stray_detection_afterwards_is_no_evidence(self):
        before = flight((0, 300), (450, 0), (0.0, 0.1, 0.2))
        after = [(0.3 + t, p) for t, p in flight((135, 300), (450, 0), (0.0, 0.1, 0.2))]
        after.append((0.7, np.array([900.0, 700.0])))
        self.assertIsNone(veo_events.kink(before, after, self.tall))

    def test_needs_three_sightings_afterwards(self):
        before = flight((0, 300), (450, 0), (0.0, 0.1, 0.2))
        after = [(0.3, np.array([135.0, 300.0])), (0.4, np.array([150.0, 200.0]))]
        self.assertIsNone(veo_events.kink(before, after, self.tall))

    def test_ball_knocked_sideways_in_flight(self):
        before = flight((0, 300), (450, 0), (0.0, 0.1, 0.2))
        after = [(0.3 + t, p) for t, p in flight((135, 300), (0, -450), (0.0, 0.1, 0.2, 0.3))]
        self.assertGreater(veo_events.deflection(before, after, self.tall, flying=True), veo_events.HEADED)


class BallWidth(unittest.TestCase):
    def frames(self, radius):
        pictures = []
        for x in (60, 100, 140):
            picture = np.full((200, 200, 3), 60, np.uint8)
            cv2.circle(picture, (x, 100), radius, (240, 240, 240), -1)
            pictures.append(picture)
        return pictures

    def test_measures_the_moving_ball(self):
        before, frame, after = self.frames(6)
        self.assertAlmostEqual(veo_ball.ball_width(before, frame, after, 100, 100), 13, delta=2)

    def test_nothing_moving_cannot_be_measured(self):
        still = np.full((200, 200, 3), 60, np.uint8)
        self.assertIsNone(veo_ball.ball_width(still, still, still, 100, 100))

    def test_too_close_to_the_edge(self):
        before, frame, after = self.frames(6)
        self.assertIsNone(veo_ball.ball_width(before, frame, after, 10, 100))


if __name__ == "__main__":
    unittest.main()

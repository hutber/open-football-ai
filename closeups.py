"""Find close-ups in decoded frames. No identities, saved faces or embeddings."""

from pathlib import Path

import cv2

MODEL = Path(__file__).parent / "models" / "face_detection_yunet_2023mar.onnx"


class FaceSamples:
    def __init__(self, fps):
        self.fps = fps
        self.index = 0
        self.hits = []
        cv2.setNumThreads(1)
        self.model = cv2.FaceDetectorYN.create(str(MODEL), "", (320, 180), 0.68, 0.3)

    def __call__(self, frames):
        # Reuse the motion pass. Require a face at least 12% of frame height.
        for frame in frames:
            index = self.index
            self.index += 1
            if index % 2 == 0:
                self.sample(frame, index / self.fps)

    def sample(self, gray, seconds):
        height, width = gray.shape
        self.model.setInputSize((width, height))
        _, boxes = self.model.detect(cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR))
        if boxes is not None and any(round(float(box[3])) >= height * 0.12 for box in boxes):
            self.hits.append(seconds)


def intervals(times):
    """Require repeated detections and merge overlapping two-second handles."""
    runs = []
    for t in sorted(times):
        if not runs or t - runs[-1][-1] > 0.65:
            runs.append([])
        runs[-1].append(t)
    spans = []
    for run in runs:
        if len(run) < 2:
            continue
        lo, hi = run[0], run[-1]
        if spans and lo - spans[-1][1] <= 4:
            spans[-1] = (spans[-1][0], hi)
        else:
            spans.append((lo, hi))
    return spans

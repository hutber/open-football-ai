"""Rebuild the bundled text vectors. Only needed when editing the descriptions.

Run in a directory containing the Xenova CLIP tokenizer.json and
text_model_quantized.onnx listed in the project README, with tokenizers 0.21.4.
Video processing only uses the generated vectors and the vision model.
"""

from pathlib import Path

import numpy as np
import onnxruntime as ort
from tokenizers import Tokenizer

labels = {
    "game": [
        "a soccer match",
        "a video of a game of association football",
        "a video frame of amateur soccer players during a match",
        "a group of people playing soccer on a football pitch",
    ],
    "wide": [
        "a wide angle view of soccer players on the field",
        "distant players on a soccer pitch at an amateur football match",
        "a drone shot of a soccer match from above",
    ],
    "goal": [
        "a soccer goalkeeper in front of the goal",
        "a soccer goal being scored",
        "a football game filmed from a camera inside the soccer goal net",
    ],
    "player": [
        "a soccer player in a football shirt on the pitch",
        "a team of soccer players celebrating a goal",
        "a soccer player kicking a football",
    ],
    "indoor": ["an indoor soccer game", "a futsal match"],
    "non": [
        "a video unrelated to sports",
        "a home video",
        "a photo of everyday life",
        "a random snapshot",
    ],
    "people": [
        "a portrait of a person",
        "a crowd of spectators",
        "a person talking to the camera",
        "someone standing around outdoors",
    ],
    "outdoor": [
        "a landscape with trees",
        "a grassy lawn",
        "an empty grass field",
        "a park with people walking",
    ],
    "sky": ["the sky with clouds", "trees and sky", "a video of the ground"],
    "inside": ["an indoor room", "inside a house", "an office", "an indoor scene"],
    "covered": [
        "a blank screen",
        "a blurry image",
        "a blocked camera lens",
        "a close up of fabric",
        "a black frame",
    ],
    "tv": [
        "a television test pattern",
        "a computer screen",
        "a title card with text",
        "a logo on a background",
    ],
    "empty": [
        "an empty soccer field with no players",
        "an empty soccer goal net",
        "an empty football pitch",
    ],
    "street": ["a road with cars", "a street in a city", "a parking lot"],
    "rugby": ["a game of rugby", "rugby players tackling each other"],
    "cricket": ["a cricket match", "a cricket pitch"],
    "baseball": ["a baseball game", "a baseball field"],
    "gridiron": ["an American football game", "US football players wearing helmets"],
    "court": ["a game of basketball", "a basketball court"],
    "tennis": ["a tennis match", "a tennis court"],
    "golf": ["a golf course", "a golfer playing golf"],
}
if __name__ == "__main__":
    t = Tokenizer.from_file("tokenizer.json")
    opts = ort.SessionOptions()
    opts.intra_op_num_threads = 3
    model = ort.InferenceSession("text_model_quantized.onnx", opts, providers=["CPUExecutionProvider"])

    def encode(text):
        ids = np.array([t.encode(text).ids], dtype=np.int64)
        v = model.run(None, {"input_ids": ids})[0][0]
        return v / np.linalg.norm(v)

    def centroid(prompts):
        mean = np.mean([encode(p) for p in prompts], axis=0)
        return mean / np.linalg.norm(mean)

    np.savez(
        Path(__file__).with_name("football_labels.npz"),
        **{name: centroid(g) for name, g in labels.items()},
    )

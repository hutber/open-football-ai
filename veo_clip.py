"""Download one moment from the local Veo preview, with optional crop and tracking overlay."""

from __future__ import annotations

import re
from bisect import bisect_left
from functools import lru_cache

import av
import cv2
import numpy as np

from veo_reel import remux
from veo_tracker import still

LIME = (115, 255, 192)  # OpenCV BGR, matching the review canvas.
ZOOM_LEVELS = (0, 25, 50, 75, 100, 150)


def rows_at(player, when):
    """Keep to the selected continuous sighting, even when another passage overlaps."""
    if not player:
        return []
    event = next((e for e in player["events"] if e["t"] == when), None)
    runs = reversed(player["runs"])
    fallback = []
    for run in runs:
        rows = run["rows"]
        if not rows or not rows[0]["t"] - 0.1 <= when <= rows[-1]["t"] + 0.1:
            continue
        if not event or not event["seed"] or run["seed"] == event["seed"]:
            return rows
        if not fallback:
            fallback = rows
    return fallback


def filename(source, name, when, zoom, box):
    def slug(text):
        return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")

    seconds = int(when)
    stamp = f"{seconds // 3600:02d}-{seconds // 60 % 60:02d}-{seconds % 60:02d}"
    stem = slug(source.stem)[:90] or "veo"
    player = slug(name)[:48]
    return (
        "-".join(
            filter(None, [stem, player, stamp, f"zoom-{zoom}" if zoom else "full", "box" if box else ""])
        )
        + ".mp4"
    )


def make_label(name, height):
    from PIL import Image, ImageDraw, ImageFont

    try:
        font = ImageFont.truetype("DejaVuSans-Bold.ttf", max(11, round(height * 23 / 1080)))
    except OSError:
        font = ImageFont.load_default()
    name = " ".join(name.split())[:24]
    pad = max(4, round(height * 12 / 1080))
    w = round(font.getlength(name)) + 2 * pad
    h = max(18, round(height * 37 / 1080))
    tile = Image.new("RGBA", (w, h))
    draw = ImageDraw.Draw(tile)
    draw.rounded_rectangle((0, 0, w - 1, h - 1), radius=round(h * 0.18), fill=(*LIME[::-1], 255))
    draw.text((w / 2, h / 2), name, font=font, anchor="mm", fill="#131a0e")
    return np.asarray(tile)


@lru_cache(maxsize=1)
def preview_frame(path, when):
    return still(path, when)


@lru_cache(maxsize=32)
def filmstrip(path, start, end):
    """One sprite of evenly spaced source frames for the trim timeline."""
    tiles = []
    with av.open(str(path)) as movie:
        stream = movie.streams.video[0]
        stream.thread_count = 3
        origin = stream.start_time or 0
        for i in range(12):
            target = origin + int((start + (i + 0.5) * (end - start) / 12) / stream.time_base)
            movie.seek(target, stream=stream)
            picture = None
            for frame in movie.decode(stream):
                picture = frame
                if frame.pts is not None and frame.pts >= target:
                    break
            if picture is None:
                raise ValueError("Missing preview frame.")
            tiles.append(picture.reformat(width=192, height=108, format="bgr24").to_ndarray())
    return cv2.imencode(".jpg", np.hstack(tiles), [cv2.IMWRITE_JPEG_QUALITY, 86])[1].tobytes()


class Clip:
    def __init__(self, session, body):
        player = session.active
        if body.get("key") != session.key or body.get("id") != session.data["active"]:
            raise ValueError("The selected player changed. Reopen Download clip.")
        self.path = session.preview
        self.duration = session.duration
        self.when = session.time(body["t"])
        self.zoom = body["zoom"]
        self.box = body["box"]
        if type(self.zoom) is not int or self.zoom not in ZOOM_LEVELS or type(self.box) is not bool:
            raise ValueError("Choose a zoom and box setting.")
        before, after = body["before"], body["after"]
        if not all(type(n) in (int, float) and 0 <= n <= 30 for n in (before, after)):
            raise ValueError("Enter seconds from 0 to 30.")
        self.start = max(0, self.when - before)
        self.end = min(self.duration, self.when + after)
        if self.end - self.start < 0.09999:
            raise ValueError("Include at least 0.1 seconds.")
        self.name = player["name"] if player else ""
        self.filename = filename(session.path, self.name, self.when, self.zoom, self.box)
        self.w, self.h = session.w, session.h
        scale = 1 + self.zoom / 100
        self.cw = round(self.w / scale)
        self.ch = round(self.h / scale)
        self.point = body.get("point")
        if self.point is not None:
            if (
                not isinstance(self.point, list)
                or len(self.point) != 2
                or not all(
                    type(v) is int and 0 <= v < limit for v, limit in zip(self.point, (self.w, self.h))
                )
            ):
                raise ValueError("Choose a point inside the video.")
        rows = rows_at(player, self.when)
        if self.point and rows:
            nearest = min(rows, key=lambda r: abs(r["t"] - self.when))
            x, y, w, h = nearest["box"]
            if not (x <= self.point[0] <= x + w and y <= self.point[1] <= y + h):
                rows = []
        self.times = [r["t"] for r in rows]
        self.boxes = np.asarray([r["box"] for r in rows])
        self.tracked = self.at(self.when) is not None
        if self.box and not self.tracked:
            raise ValueError("Track the player at this moment before adding a box.")
        if self.box:
            self.label = make_label(self.name, self.h)

    def at(self, t):
        """Interpolate the 6 fps detections without drawing through gaps."""
        if not self.times:
            return None
        j = bisect_left(self.times, t)
        if j == 0 or j == len(self.times):
            i = 0 if j == 0 else -1
            return self.boxes[i] if abs(t - self.times[i]) <= 0.1 else None
        a, b = self.times[j - 1 : j + 1]
        if b - a > 0.25:
            i = j - 1 if t - a < b - t else j
            return self.boxes[i] if abs(t - self.times[i]) <= 0.09 else None
        return self.boxes[j - 1] + (self.boxes[j] - self.boxes[j - 1]) * ((t - a) / (b - a))

    def origin(self, t):
        if not self.zoom:
            return 0, 0
        if self.tracked:
            # Smooth camera movement separately from the tighter player box.
            # Hold the last known framing outside the tracked passage.
            sample = np.linspace(t - 0.4, t + 0.4, 9)
            centres = self.boxes[:, :2] + self.boxes[:, 2:] / 2
            x, y = [np.interp(sample, self.times, col).mean() for col in centres.T]
        else:
            x, y = self.point or (self.w / 2, self.h / 2)
        return (
            max(0, min(self.w - self.cw, round(x - self.cw / 2))),
            max(0, min(self.h - self.ch, round(y - self.ch / 2))),
        )

    def paint(self, image, t):
        left, top = self.origin(t)
        if self.zoom:
            crop = image[top : top + self.ch, left : left + self.cw]
            image = cv2.resize(crop, (self.w, self.h), interpolation=cv2.INTER_LINEAR)
        bounds = self.at(t) if self.box else None
        if bounds is None:
            return image
        if not self.zoom:
            image = image.copy()
        x, y, w, h = bounds
        sx, sy = self.w / self.cw, self.h / self.ch
        padding = 8 * self.h / 1080
        a, b = round((x - left - padding) * sx), round((y - top - padding) * sy)
        c, d = round((x + w - left + padding) * sx), round((y + h - top + padding) * sy)
        cv2.rectangle(image, (a, b), (c, d), LIME, max(2, round(self.h / 270)), cv2.LINE_AA)
        tag = self.label[: self.h, : self.w]
        th, tw = tag.shape[:2]
        tx = max(0, min(self.w - tw, round((a + c - tw) / 2)))
        ty = b - th - 7 if b >= th + 7 else min(self.h - th, max(0, d + 7))
        dest = image[ty : ty + th, tx : tx + tw]
        alpha = tag[:, :, 3:] / 255.0
        dest[:] = tag[:, :, 2::-1] * alpha + dest * (1 - alpha)
        return image

    def poster(self):
        t, image = preview_frame(self.path, min(self.when, max(0, self.duration - 0.05)))
        image = self.paint(image, t)
        if self.w > 1024:
            image = cv2.resize(
                image, (1024, round(1024 * self.h / self.w)), interpolation=cv2.INTER_AREA
            )
        return cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 93])[1].tobytes()

    def write(self, dest):
        if not self.zoom and not self.box:
            remux(self.path, dest, [[self.start, self.end]], self.duration)
            return
        with av.open(str(self.path)) as movie, av.open(dest, "w", format="mp4") as out:
            video = movie.streams.video[0]
            video.thread_count = 3
            encoder = out.add_stream("libx264", rate=video.average_rate or 30)
            encoder.width, encoder.height = self.w, self.h
            encoder.pix_fmt = "yuv420p"
            encoder.thread_count = 4
            encoder.options = {"preset": "veryfast", "crf": "17"}
            encoder.time_base = encoder.codec_context.time_base = video.time_base
            streams = [video, *movie.streams.audio[:1]]
            sound = out.add_stream_from_template(streams[1]) if len(streams) > 1 else None
            movie.seek(int(self.start / video.time_base), stream=video)
            count = 0
            for packet in movie.demux(streams):
                if packet.stream.index != video.index:
                    if packet.pts is None or packet.dts is None:
                        continue
                    t = float(packet.pts * packet.time_base)
                    if self.start <= t < self.end:
                        delta = round(self.start / packet.time_base)
                        packet.pts -= delta
                        packet.dts -= delta
                        packet.stream = sound
                        out.mux(packet)
                    continue
                finished = False
                for frame in packet.decode():
                    if frame.pts is None:
                        continue
                    t = float(frame.pts * video.time_base)
                    if t >= self.end:
                        finished = True
                        break
                    if t < self.start:
                        continue
                    picture = self.paint(frame.to_ndarray(format="bgr24"), t)
                    rendered = av.VideoFrame.from_ndarray(picture, format="bgr24")
                    rendered.pts = frame.pts - round(self.start / video.time_base)
                    rendered.time_base = video.time_base
                    out.mux(encoder.encode(rendered))
                    count += 1
                if finished:
                    break
            if not count:
                raise ValueError("No frames in this time range.")
            out.mux(encoder.encode())

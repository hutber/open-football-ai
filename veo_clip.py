"""Download one moment from the local Veo preview, with optional crop and tracking overlay."""

from __future__ import annotations

import re
import unicodedata
from bisect import bisect_left
from contextlib import ExitStack
from functools import lru_cache

import av
import cv2
import numpy as np

from veo_colour import colour_grade
from veo_reel import cut_for, remux, windows
from veo_tracker import still, track

LIME = (115, 255, 192)  # OpenCV BGR, matching the review canvas.
AMBER = (129, 218, 255)
MAX_ZOOM = 400  # Percent added to the full frame, in steps of ZOOM_STEP. Matches the Download slider.
ZOOM_STEP = 5


def valid_zoom(zoom):
    return type(zoom) is int and 0 <= zoom <= MAX_ZOOM and zoom % ZOOM_STEP == 0


def rows_at(player, when):
    """Keep to the selected continuous sighting, even when another passage overlaps."""
    if not player:
        return []
    event = next((e for e in player["events"] if e["t"] == when), None)
    runs = reversed(player["runs"])
    fallback = []
    hidden = {a["index"] for a in player.get("removed_shirts", []) if a.get("profile")}
    for run in runs:
        if run["seed"].get("index") in hidden:
            continue
        rows = run["rows"]
        if not rows or not rows[0]["t"] - 0.1 <= when <= rows[-1]["t"] + 0.1:
            continue
        if not event or not event["seed"] or run["seed"] == event["seed"]:
            return rows
        if not fallback:
            fallback = rows
    return fallback


def slug(text, limit, sep="-"):
    # Keep the HTTP filename ASCII and leave room for the camera and grading suffixes.
    plain = unicodedata.normalize("NFKD", text.casefold()).encode("ascii", "ignore").decode()
    return re.sub("[^a-z0-9]+", sep, plain).strip(sep)[:limit].rstrip(sep)


def fixture(source, recorded_at):
    """Use only the folders inside the library. The season takes priority over camera dates."""
    folders = source.parent.parts
    club = slug(folders[0], 32, "_") if folders else ""
    year = ""
    for folder in folders[1:]:
        if match := re.search(r"(?<!\d)(?:19|20)\d{2}(?!\d)", folder):
            year = match[0]
            break
        # Older seasons such as Mayfield/0607.
        if re.fullmatch(r"\d{4}", folder) and int(folder[2:]) == int(folder[:2]) + 1:
            year = f"20{folder[:2]}-{folder[2:]}"
            break
    if not year and (match := re.match(r"(?:19|20)\d{2}", recorded_at)):
        year = match[0]
    game = slug(source.stem, 70)
    # Raw camera IDs alone don't identify the fixture.
    if re.fullmatch(r"(?:s|file|gopr|img|dsc|mvi)-?\d+|match|game", game):
        context = [f for f in folders[1:] if f != year and f.casefold() != "clips"]
        game = slug("-".join([*context, game]), 70)
    return club, year, game or "game"


def filename(session, player, when, action, zoom, box):
    if not isinstance(action, str) or len(action) > 32:
        raise ValueError("Use up to 32 characters for the clip action.")
    club, year, game = fixture(session.library_path, session.recorded_at)
    name = slug(player["name"], 42) if player else ""
    number = session.profiles.get(player).get("number") if player else ""
    shirt = "no" + slug(str(number), 3) if number else ""
    seconds = int(when)
    stamp = f"{seconds // 3600:02d}-{seconds // 60 % 60:02d}-{seconds % 60:02d}"
    parts = [club, year, game, name, shirt, stamp, slug(action, 32) or "clip"]
    if zoom:
        parts.append(f"zoom-{zoom}")
    if box:
        parts.append("box")
    return "-".join(filter(None, parts)) + ".mp4"


def make_label(name, height, uncertain=False):
    from PIL import Image, ImageDraw, ImageFont

    try:
        font = ImageFont.truetype("DejaVuSans-Bold.ttf", max(11, round(height * 23 / 1080)))
    except OSError:
        font = ImageFont.load_default()
    name = " ".join(name.split())[:24] + (" ?" if uncertain else "")
    pad = max(4, round(height * 12 / 1080))
    w = round(font.getlength(name)) + 2 * pad
    h = max(18, round(height * 37 / 1080))
    tile = Image.new("RGBA", (w, h))
    draw = ImageDraw.Draw(tile)
    colour = AMBER if uncertain else LIME
    draw.rounded_rectangle((0, 0, w - 1, h - 1), radius=round(h * 0.18), fill=(*colour[::-1], 255))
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


def draw_box(image, bounds, label, accent, crop, ball):
    height, width = image.shape[:2]
    left, top, cw, ch = crop
    x, y, w, h = bounds
    if x + w <= left or y + h <= top or x >= left + cw or y >= top + ch:
        return
    sx, sy = width / cw, height / ch
    padding = 8 * height / 1080
    a, b = round((x - left - padding) * sx), round((y - top - padding) * sy)
    c, d = round((x + w - left + padding) * sx), round((y + h - top + padding) * sy)
    cv2.rectangle(image, (a, b), (c, d), accent, max(2, round(height / 270)), cv2.LINE_AA)
    tag = label[:height, :width]
    th, tw = tag.shape[:2]
    tx = max(0, min(width - tw, round((a + c - tw) / 2)))
    ty = b - th - 7 if b >= th + 7 else min(height - th, max(0, d + 7))
    dest = image[ty : ty + th, tx : tx + tw]
    alpha = tag[:, :, 3:] / 255.0
    dest[:] = tag[:, :, 2::-1] * alpha + dest * (1 - alpha)
    if ball:
        centre = round((ball[0] - left) * sx), round((ball[1] - top) * sy)
        cv2.circle(image, centre, round((ball[2] * 0.75 + 5) * sx), (255, 255, 255), 3, cv2.LINE_AA)


def pan_position(value):
    """An explicit crop centre, as fractions of the camera picture without its black bars."""
    if value is not None and (
        not isinstance(value, list)
        or len(value) != 2
        or not all(type(n) in (int, float) and 0 <= n <= 1 for n in value)
    ):
        raise ValueError("Choose a position inside the camera picture.")
    return value


def crop_origin(w, h, cw, ch, x, y, pan):
    if pan is not None:
        x, y = pan[0] * w, pan[1] * h
    return max(0, min(w - cw, round(x - cw / 2))), max(0, min(h - ch, round(y - ch / 2)))


def view_range(value, begin, end):
    """A pane may cover a shorter interval than the combined download."""
    if value is None:
        return [begin, end]
    if (
        not isinstance(value, list)
        or len(value) != 2
        or not all(type(n) in (int, float) for n in value)
        or not begin - 1e-6 <= value[0] < value[1] <= end + 1e-6
        or value[1] - value[0] < 0.09999
    ):
        raise ValueError("Choose a valid time range for each camera.")
    return value


@lru_cache(maxsize=8)
def camera_track(path, when, x, y, duration):
    # Reuse the preview's track for the MP4. The cached camera path identifies its cut.
    return track(path, when, x, y, duration)


class CameraFrames:
    """Read a cached angle in match time, holding the nearest end outside its cut."""

    def __init__(self, movie, start, when, width, height, view, anchor, name):
        stream = movie.streams.video[0]
        stream.thread_count = 2
        origin = stream.start_time or 0
        self.origin = float(origin * stream.time_base)
        if when > start:
            movie.seek(origin + int((when - start) / stream.time_base), stream=stream)
        self.frames = (
            (start + float((frame.pts - origin) * stream.time_base), frame)
            for frame in movie.decode(stream)
            if frame.pts is not None
        )
        first = next(self.frames, None)
        if first is None:
            raise ValueError("No frames available for this camera.")
        self.current = first[1]
        self.next_frame = next(self.frames, None)
        ratio = stream.width * float(stream.sample_aspect_ratio or 1) / stream.height
        self.width = min(width, max(1, round(height * ratio)))
        self.height = min(height, max(1, round(width / ratio)))
        self.zoom = view.get("zoom", 0)
        self.grade = view["grade"]
        self.pan = view.get("pan")
        self.centre = (0.5, 0.5)
        self.interval = view.get("range")
        self.tracking = []
        if view.get("point") is not None:
            # Clicks are relative to the full tile, including letterboxing.
            px, py = view["point"]
            x = int(((px - 0.5) * width / self.width + 0.5) * stream.width)
            y = int(((py - 0.5) * height / self.height + 0.5) * stream.height)
            if not (0 <= x < stream.width and 0 <= y < stream.height):
                raise ValueError("Click inside the camera picture.")
            duration = float(stream.duration * stream.time_base) if stream.duration else movie.duration / av.time_base
            moment = max(0, min(anchor - start, duration - 0.05))
            self.tracking = camera_track(movie.name, moment, x, y, duration)
            self.label = make_label(name, self.height)
        self.image = None

    def at(self, when):
        # One forward pass per view. Cameras can have different frame rates.
        if self.interval:
            when = max(self.interval[0], min(when, self.interval[1] - 1e-6))
        while self.next_frame and self.next_frame[0] <= when:
            _, self.current = self.next_frame
            self.next_frame = next(self.frames, None)
            self.image = None
        if self.image is None:
            self.image = self.render()
        return self.image

    def render(self):
        if not self.zoom and not self.tracking:
            picture = self.current.reformat(
                width=self.width, height=self.height, format="bgr24"
            ).to_ndarray()
            return self.grade(picture) if self.grade else picture
        image = self.current.to_ndarray(format="bgr24")
        h, w = image.shape[:2]
        scale = 1 + self.zoom / 100
        cw, ch = round(w / scale), round(h / scale)
        x, y = w / 2, h / 2
        if self.tracking:
            t = self.current.time - self.origin
            row = min(self.tracking, key=lambda r: abs(r["t"] - t))
            a, b, bw, bh = row["box"]
            x, y = a + bw / 2, b + bh / 2
        left, top = crop_origin(w, h, cw, ch, x, y, self.pan)
        self.centre = ((left + cw / 2) / w, (top + ch / 2) / h)
        picture = cv2.resize(image[top : top + ch, left : left + cw], (self.width, self.height))
        if self.grade:
            picture = self.grade(picture)
        if self.tracking and abs(row["t"] - t) < 0.1:
            draw_box(picture, row["box"], self.label, LIME, (left, top, cw, ch), row.get("ball"))
        return picture


def columns_for(count):
    """Use a 2×2 grid for three or four cameras in both the preview and MP4."""
    return min(count, 2) if count <= 4 else 3


class SplitScreen:
    """Arrange the selected playback cameras in download order."""

    def __init__(self, session, player, views, begin, end, show_match=True):
        if not player or not isinstance(views, list) or not views:
            raise ValueError("Choose a clip with linked cameras.")
        if type(show_match) is not bool or len(views) + show_match > 4:
            raise ValueError("Choose up to four camera views.")
        self.show_match = show_match
        self.name = player["name"]
        self.cameras = []
        self.graded = False
        events = {e["t"]: e for e in player["events"]}
        seen = set()
        for view in views:
            if not isinstance(view, dict) or type(view.get("t")) not in (int, float):
                raise ValueError("Invalid camera selection.")
            t, index, extra = view["t"], view["index"], view.get("extra") is True
            # A camera switched on by hand is addressed by its place among the folder's cameras.
            angle = (session.camera_angle if extra else session.angle)(player["id"], t, index)
            cut = cut_for(t, session.duration, events[t].get("cut"))
            start = max(cut[0], t - angle["t"])
            asked = view["cut"]
            same = (
                isinstance(asked, list)
                and len(asked) == 2
                and all(type(n) in (int, float) for n in asked)
                and abs(asked[0] - start) <= (0.01 if extra else 0)
                and asked[1] == cut[1]
            )
            if (t, index, extra) in seen or not same:
                raise ValueError("The camera selection changed. Reopen Download clip.")
            seen.add((t, index, extra))
            zoom = view.get("zoom", 0)
            if not valid_zoom(zoom):
                raise ValueError("Choose a valid zoom for each camera.")
            pan_position(view.get("pan"))
            point = view.get("point")
            if point is not None and (
                not isinstance(point, list)
                or len(point) != 2
                or not all(type(n) in (int, float) and 0 <= n <= 1 for n in point)
            ):
                raise ValueError("Choose a shirt in the selected camera.")
            if view.get("range") is not None:
                a, b = view_range(view["range"], begin, end)
                # Only request a new preview when extending beyond the existing angle.
                cut = [min(a, cut[0]), max(b, cut[1])]
                start = max(cut[0], t - angle["t"])
            options = dict(view, grade=colour_grade(view.get("colour")))
            self.graded |= options["grade"] is not None
            self.cameras.append((start, dict(angle), t, cut, options))
        self.prepare = session.angle_clip
        # Same priority and visibility as the player canvas in frontend/lib/overlay.js.
        hidden = {a["index"] for a in player.get("removed_shirts", []) if a.get("profile")}
        self.tracks = [
            (bool(run["seed"].get("profile")), run["rows"])
            for run in reversed(player["runs"])
            if show_match
            and run["seed"].get("index") not in hidden
            and run["rows"]
            and run["rows"][0]["t"] <= end + 0.09
            and run["rows"][-1]["t"] >= begin - 0.09
        ]
        self.tracks.sort(key=lambda track: track[0])
        # Match the row-major layout in cameraGrid, within a 4K output frame.
        count = len(views) + show_match
        self.columns = columns_for(count)
        rows = (count + self.columns - 1) // self.columns
        scale = min(1, 3840 / (session.w * self.columns), 2160 / (session.h * rows))
        self.w = 2 * int(session.w * scale / 2)
        self.h = 2 * int(session.h * scale / 2)
        self.size = self.w * self.columns, self.h * rows

    def overlay(self, t):
        for uncertain, rows in self.tracks:
            if rows[0]["t"] - 0.09 <= t <= rows[-1]["t"] + 0.09:
                for row in rows:
                    if abs(row["t"] - t) < 0.09:
                        return row["box"], uncertain, row.get("ball")
        return None, False, None

    def open(self, stack, when, anchor):
        return [
            CameraFrames(
                stack.enter_context(av.open(str(self.prepare(angle, t, cut)))),
                start,
                when,
                self.w,
                self.h,
                view,
                anchor,
                self.name,
            )
            for start, angle, t, cut, view in self.cameras
        ]

    def compose(self, main, views, when):
        width, height = self.size
        grid = np.zeros((height, width, 3), dtype=np.uint8)
        if self.show_match:
            if main.shape[:2] != (self.h, self.w):
                main = cv2.resize(main, (self.w, self.h), interpolation=cv2.INTER_AREA)
            grid[: self.h, : self.w] = main
        for i, view in enumerate(views, int(self.show_match)):
            x = i % self.columns * self.w + (self.w - view.width) // 2
            y = i // self.columns * self.h + (self.h - view.height) // 2
            grid[y : y + view.height, x : x + view.width] = view.at(when)
        return grid


class Clip:
    def __init__(self, session, body, uid=None):
        self.progress = 0
        player = session.person(uid) if uid else session.active
        if body.get("key") != session.key or body.get("id") != (uid or session.data["active"]):
            raise ValueError("The selected player changed. Reopen Download clip.")
        self.path = session.preview
        self.duration = session.duration
        self.when = session.time(body["t"])
        # The preview may show another moment of the clip. The clip itself stays anchored on t.
        self.look = body.get("at", self.when)
        if type(self.look) not in (int, float) or not 0 <= self.look <= self.duration:
            raise ValueError("Choose a moment inside the clip.")
        self.zoom = body["zoom"]
        self.grade = colour_grade(body.get("colour"))
        self.pan = pan_position(body.get("pan"))
        self.box = body["box"]
        if not valid_zoom(self.zoom):
            raise ValueError("Choose a zoom and box setting.")
        before, after = body["before"], body["after"]
        if not all(
            type(n) in (int, float) and 0 <= n <= max(30, self.duration) for n in (before, after)
        ):
            raise ValueError("Enter a valid clip duration.")
        if max(before, after) > 30:
            # Long edits and chains of overlapping cuts must stay inside a saved passage.
            if not (body.get("passage") is True or "split" in body) or not player or not player["events"]:
                raise ValueError("Enter seconds from 0 to 30.")
            edits = {e["t"]: e.get("cut") for e in player["events"]}
            if not any(
                a - 1e-6 <= self.when - before and self.when + after <= b + 1e-6
                for a, b in windows(edits, self.duration, edits)
            ):
                raise ValueError("The touches in this passage changed. Reopen Download clip.")
        self.start = max(0, self.when - before)
        self.end = min(self.duration, self.when + after)
        if self.end - self.start < 0.09999:
            raise ValueError("Include at least 0.1 seconds.")
        self.show_match = body.get("showMatch", True)
        if type(self.show_match) is not bool or not self.show_match and "split" not in body:
            raise ValueError("Select at least one camera.")
        self.match_range = view_range(body.get("matchRange"), self.start, self.end)
        self.split = None
        if "split" in body:
            self.split = SplitScreen(
                session, player, body["split"], self.start, self.end, self.show_match
            )
        self.name = player["name"] if player else ""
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
        self.follow = self.at(self.when) is not None
        self.tracked = bool(self.split.tracks) if self.split else self.follow
        if self.split and self.box is None:
            self.box = self.tracked
        if type(self.box) is not bool:
            raise ValueError("Choose a zoom and box setting.")
        if self.box and not self.tracked:
            raise ValueError("Track the player at this moment before adding a box.")
        if self.box:
            self.label = make_label(self.name, self.h)
            if self.split:
                self.uncertain_label = make_label(self.name, self.h, uncertain=True)
        # Long passages can be centred between touches. Name them after the selected touch.
        moment = body.get("touchTime", self.when)
        touch = player and any(e["t"] == moment for e in player["events"])
        if not touch:
            moment = self.when
        action = body.get("clipAction", "Touch" if touch else "Clip")
        solo = self.split and not self.show_match and len(body["split"]) == 1
        zoom, box = self.zoom, self.box
        if solo:
            view = body["split"][0]
            zoom, box = view.get("zoom", 0), view.get("point")
        self.filename = filename(session, player, moment, action, zoom, box)
        if solo:
            self.filename = self.filename.removesuffix(".mp4") + "-camera.mp4"
        elif self.split:
            self.filename = self.filename.removesuffix(".mp4") + "-side-by-side.mp4"
        if self.grade or (self.split and self.split.graded):
            self.filename = self.filename.removesuffix(".mp4") + "-graded.mp4"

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
        if self.follow and self.pan is None:
            # Smooth camera movement separately from the tighter player box.
            # Hold the last known framing outside the tracked passage.
            sample = np.linspace(t - 0.4, t + 0.4, 9)
            centres = self.boxes[:, :2] + self.boxes[:, 2:] / 2
            x, y = [np.interp(sample, self.times, col).mean() for col in centres.T]
        else:
            x, y = self.point or (self.w / 2, self.h / 2)
        return crop_origin(self.w, self.h, self.cw, self.ch, x, y, self.pan)

    def paint(self, image, t):
        left, top = self.origin(t)
        if self.zoom:
            crop = image[top : top + self.ch, left : left + self.cw]
            image = cv2.resize(crop, (self.w, self.h), interpolation=cv2.INTER_LINEAR)
        if self.grade:
            image = self.grade(image)
        if not self.box:
            return image
        bounds, uncertain, ball = self.split.overlay(t) if self.split else (self.at(t), False, None)
        if bounds is None:
            return image
        if not self.zoom:
            image = image.copy()
        label = self.uncertain_label if uncertain else self.label
        draw_box(image, bounds, label, AMBER if uncertain else LIME, (left, top, self.cw, self.ch), ball)
        return image

    def poster(self):
        t, image = self.look, None
        # Actual crop centres and picture sizes in grid order, for dragging in the browser.
        self.framing = []
        if self.show_match:
            t, image = preview_frame(self.path, min(self.look, max(0, self.duration - 0.05)))
            image = self.paint(image, t)
            left, top = self.origin(t)
            self.framing.append(((left + self.cw / 2) / self.w, (top + self.ch / 2) / self.h, 1, 1))
        if self.split:
            with ExitStack() as stack:
                views = self.split.open(stack, t, self.when)
                image = self.split.compose(image, views, t)
                self.framing.extend(
                    (*v.centre, v.width / self.split.w, v.height / self.split.h) for v in views
                )
        height, width = image.shape[:2]
        if width > 1024:
            image = cv2.resize(
                image, (1024, round(1024 * height / width)), interpolation=cv2.INTER_AREA
            )
        return cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 93])[1].tobytes()

    def write(self, dest):
        if not self.zoom and not self.box and not self.split and not self.grade:
            remux(self.path, dest, [[self.start, self.end]], self.duration)
            return
        with (
            ExitStack() as stack,
            av.open(str(self.path)) as movie,
            av.open(dest, "w", format="mp4") as out,
        ):
            views = self.split.open(stack, self.start, self.when) if self.split else []
            video = movie.streams.video[0]
            video.thread_count = 3
            encoder = out.add_stream("libx264", rate=video.average_rate or 30)
            encoder.width, encoder.height = self.split.size if self.split else (self.w, self.h)
            encoder.pix_fmt = "yuv420p"
            encoder.thread_count = 4
            encoder.options = {"preset": "veryfast", "crf": "17"}
            encoder.time_base = encoder.codec_context.time_base = video.time_base
            streams = [video, *movie.streams.audio[:1]]
            sound = out.add_stream_from_template(streams[1]) if len(streams) > 1 else None
            movie.seek(int(self.start / video.time_base), stream=video)
            count = 0
            match = None
            a, b = self.match_range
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
                    # Keep the match clock and audio even when its picture is switched off.
                    if self.show_match:
                        if t < a:
                            if match is None:
                                at, first = preview_frame(self.path, a)
                                match = self.paint(first, at)
                        elif t < b or match is None:
                            match = self.paint(frame.to_ndarray(format="bgr24"), t)
                    picture = self.split.compose(match, views, t) if self.split else match
                    rendered = av.VideoFrame.from_ndarray(picture, format="bgr24")
                    rendered.pts = frame.pts - round(self.start / video.time_base)
                    rendered.time_base = video.time_base
                    out.mux(encoder.encode(rendered))
                    self.progress = min(99, int(100 * (t - self.start) / (self.end - self.start)))
                    count += 1
                if finished:
                    break
            if not count:
                raise ValueError("No frames in this time range.")
            out.mux(encoder.encode())

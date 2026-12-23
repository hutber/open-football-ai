"""Portable, user-confirmed player views stored alongside one match."""

from __future__ import annotations

import json
import math
import os
import re
import tempfile
import uuid
from pathlib import Path

import cv2
import numpy as np

from veo_pitch import portrait
from veo_shirts import number_at
from veo_tracker import choose_player, detect, still

ANGLES = ("front", "side", "back")


def shirt_number(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{0,3}", value.strip()):
        raise ValueError("Enter a shirt number of up to three digits.")
    return value.strip()


def position_code(value):
    if not isinstance(value, str) or not re.fullmatch(r"[a-zA-Z]{0,5}", value.strip()):
        raise ValueError("Enter a short position such as CB or CF.")
    return value.strip().upper()


def filename(view):
    if view["angle"] not in ANGLES or not re.fullmatch(r"[a-f0-9]{32}", view["id"]):
        raise ValueError("Invalid profile image.")
    return f"{view['angle']}-{view['id']}.png"


def capture(path, seed, angle):
    if angle not in ANGLES:
        raise ValueError("Choose front, side or back.")
    point = (seed["x"], seed["y"])
    t, frame = still(path, seed["t"])
    players, _ = detect(frame, point)
    box = choose_player(players, point)
    if box[3] < 48:
        raise ValueError("Choose a closer view of this player.")
    image = portrait(frame, box)
    digits = number_at(frame, box[:4]) if angle == "back" else None
    view = dict(
        id=uuid.uuid4().hex,
        angle=angle,
        t=t,
        x=seed["x"],
        y=seed["y"],
        box=[round(float(v), 1) for v in box[:4]],
        numbered=digits is not None,
    )
    return view, image


def write(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        f.write(data)
    try:
        os.replace(f.name, path)
    finally:
        Path(f.name).unlink(missing_ok=True)


class Profiles:
    def __init__(self, source):
        self.root = source.parent / "Touchline" / source.name
        self.size = source.stat().st_size
        self.records = {}
        self.paths = {}
        if self.root.parent.is_symlink() or self.root.is_symlink() or not self.root.is_dir():
            return
        for folder in self.root.iterdir():
            manifest = folder / "profile.json"
            if folder.is_symlink() or manifest.is_symlink() or not manifest.is_file():
                continue
            try:
                profile = json.loads(manifest.read_text(encoding="utf-8"))
                key = profile["id"]
                if (
                    profile["version"] != 1
                    or profile["size"] != self.size
                    or profile["source"] != source.name
                    or not re.fullmatch(r"[a-f0-9]{32}", key)
                    or key in self.records
                    or not isinstance(profile["name"], str)
                    or not 1 <= len(profile["name"].strip()) <= 48
                    or not isinstance(profile["views"], list)
                ):
                    continue
                shirt_number(profile["number"])
                if "variant" in profile:
                    if profile["variant"] not in ("light", "dark") or profile.get("kit") not in (
                        "Purple",
                        "Red",
                    ):
                        continue
                    profile["position"] = position_code(profile.get("position", ""))
                seen = set()
                for view in profile["views"]:
                    filename(view)
                    box = view["box"]
                    if (
                        view["id"] in seen
                        or not isinstance(box, list)
                        or len(box) != 4
                        or not all(math.isfinite(v) for v in (view["t"], view["x"], view["y"], *box))
                        or min(view["t"], view["x"], view["y"]) < 0
                        or min(box[2:]) <= 0
                    ):
                        raise ValueError("Invalid reference.")
                    seen.add(view["id"])
                self.records[key] = profile
                self.paths[key] = folder
            except (KeyError, ValueError, OSError, TypeError, OverflowError):
                continue

    def get(self, person):
        return self.records.get(person["id"], dict(number="", views=[]))

    def save(self, person, number, views, photo=None, *, shared=None, position=None):
        key = person["id"]
        number = shirt_number(number)
        previous = self.get(person)
        if previous.get("variant") and previous["number"] == number:
            shared = previous
        if shared:
            position = position_code(previous.get("position", "") if position is None else position)
        name = re.sub(r"[^a-z0-9]+", "-", person["name"].lower()).strip("-") or "player"
        folder = self.paths.get(key, self.root / f"{name}-{key[:10]}")
        if any(p.is_symlink() for p in (self.root.parent, self.root, folder)):
            raise ValueError("The player profile folder must be a real folder.")
        folder.mkdir(parents=True, exist_ok=True)
        manifest = folder / "profile.json"
        if key not in self.paths and manifest.exists():
            raise ValueError("An unrelated profile already exists at this location.")
        profile = dict(
            version=1,
            id=key,
            name=person["name"],
            number=number,
            source=self.root.name,
            size=self.size,
            views=views,
        )
        if shared:
            profile.update(kit=shared["kit"], variant=shared["variant"], position=position)
        if photo is not None:
            write(folder / filename(views[-1]), cv2.imencode(".png", photo)[1].tobytes())
        write(manifest, json.dumps(profile, indent=2, allow_nan=False).encode())
        self.paths[key] = folder
        self.records[key] = profile

    def add(self, person, number, view, image, *, shared=None, position=None):
        old = self.get(person)["views"]
        if any(abs(v["t"] - view["t"]) < 0.10 and v["angle"] == view["angle"] for v in old):
            raise ValueError("That view is already in this profile.")
        self.save(person, number, [*old, view], image, shared=shared, position=position)

    def remove(self, person, uid):
        profile = self.get(person)
        views = profile["views"]
        view = next((v for v in views if v["id"] == uid), None)
        if not view:
            raise ValueError("Unknown player view.")
        self.save(person, profile["number"], [v for v in views if v != view])
        (self.paths[person["id"]] / filename(view)).unlink(missing_ok=True)

    def image(self, person, uid):
        view = next((v for v in self.get(person)["views"] if v["id"] == uid), None)
        if not view:
            raise ValueError("Unknown player view.")
        path = self.paths[person["id"]] / filename(view)
        if path.is_symlink() or path.parent.is_symlink():
            raise ValueError("Invalid player view.")
        return path.read_bytes()

    def samples(self, person, preview):
        patches, numbers = [], []
        profile = self.get(person)
        for view in profile["views"]:
            raw = self.image(person, view["id"])
            patch = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)
            if patch is None:
                raise ValueError("Unreadable player view. Remove it and save another.")
            patches.append(patch)
            if view["angle"] == "back" and not profile.get("variant"):
                digits = number_at(still(preview, view["t"])[1], view["box"])
                if digits is not None:
                    numbers.append(digits)
        if not patches:
            raise ValueError("Save a player view first.")
        return patches, numbers

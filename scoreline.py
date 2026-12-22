"""A score changes once per confirmed goal, independently of the number of cameras."""

from __future__ import annotations

import json
import os
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile

import goal_finder as gf
from collision import Cancelled

DEFAULT_COLOURS = ("1875DC", "E43D46")
BOLD_FONT = Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf")


@dataclass(frozen=True)
class Scoreline:
    scorers: str
    colours: tuple[str, str] = DEFAULT_COLOURS
    start: tuple[int, int] = (0, 0)

    def __post_init__(self):
        if not re.fullmatch("[HA]+", self.scorers):
            raise ValueError("Choose Home or Away for each goal.")
        if len(self.colours) != 2 or not all(re.fullmatch("[a-fA-F0-9]{6}", c) for c in self.colours):
            raise ValueError("Choose two six-digit shirt colours.")
        if len(self.start) != 2 or not all(type(g) is int and 0 <= g <= 99 for g in self.start):
            raise ValueError("Starting scores must be between 0 and 99.")

    def at(self, goals):
        return tuple(n + self.scorers[:goals].count(side) for n, side in zip(self.start, "HA"))

    def validate_count(self, count):
        if len(self.scorers) != count:
            raise ValueError(f"Expected a scoring team for each of the {count} goals.")


def state_file(directory, groups):
    # Never associate choices from another match or an earlier cut with this one.
    events = [
        (name, gf.fingerprint(views[0].path), views[0].marker, views[0].window) for name, views in groups
    ]
    state = Path(os.getenv("XDG_STATE_HOME") or Path.home() / ".local/state")
    return state / "nemo-football-goals" / f"{gf.digest((str(directory), events))}.score.json"


def load(path, count):
    try:
        data = json.loads(path.read_text())
        score = Scoreline(data["scorers"], tuple(data["colours"]), tuple(data["start"]))
        score.validate_count(count)
        return score
    except (OSError, KeyError, TypeError, ValueError):
        return None


def save(path, score):
    path.parent.mkdir(exist_ok=True, parents=True)
    with NamedTemporaryFile("w", dir=path.parent, delete=False) as output:
        json.dump(asdict(score), output)
    Path(output.name).replace(path)


def suggest(groups, work, previous, ui, *, preview_needed=True):
    if previous:
        import shirt_colours

        ui.progress("Loading saved scoreline…")
        preview = shirt_colours.suggest(groups, work)[1] if preview_needed else None
        colours, scorers = previous.colours, previous.scorers
        reasons = ["Saved"] * len(groups)
    else:
        from goal_direction import analyse

        colours, scorers, reasons, preview = analyse(groups, work, ui)
    return dict(
        reasons=reasons,
        colours=colours or DEFAULT_COLOURS,
        start=previous.start if previous else (0, 0),
        scorers=scorers,
        origin="saved" if previous else "suggested" if colours else "default",
    ), preview


def review(groups, source, work, previous, ui, *, proposal=None):
    suggested, preview = proposal or suggest(groups, work, previous, ui)
    goals = [
        dict(name=name, path=str(angles[0].path), marker=angles[0].marker, window=angles[0].window)
        for name, angles in groups
    ]
    match = source.parent.parent if source.name == "Goals" else source
    return confirm(match, goals, suggested, preview, ui)


def confirm(match, goals, suggested, preview, ui, *, adding=False):
    response = ui.ask(
        "scoreline",
        match=str(match),
        goals=[dict(goal, reason=r) for goal, r in zip(goals, suggested["reasons"])],
        colours=suggested["colours"],
        start=suggested["start"],
        scorers=suggested["scorers"],
        origin=suggested["origin"],
        preview=str(preview) if preview else None,
        adding=adding,
    )
    if response is None:
        raise Cancelled()
    if not response["enabled"] and adding:
        raise Cancelled()
    if not response["enabled"]:
        return None
    score = Scoreline(response["scorers"], tuple(response["colours"]), tuple(response["start"]))
    score.validate_count(len(goals))
    return score


def lettering(colour):
    """Choose black or white type by the relative luminance of the shirt."""
    rgb = (channel / 255 for channel in bytes.fromhex(colour))
    linear = (v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in rgb)
    luminance = sum(v * w for v, w in zip(linear, (0.2126, 0.7152, 0.0722)))
    return "black" if luminance > 0.179 else "white"


def panel(score):
    """Fixed parts of the broadcast score graphic."""
    dark = "0x0A1929"
    bold = f"fontfile={BOLD_FONT}" if BOLD_FONT.is_file() else "font='DejaVu Sans'"
    home, away = score.colours
    return [
        f"drawbox=x=54:y=50:w=334:h=58:color={dark}:t=fill",
        f"drawbox=x=54:y=50:w=106:h=58:color=0x{home}:t=fill",
        f"drawbox=x=282:y=50:w=106:h=58:color=0x{away}:t=fill",
        "drawbox=x=162:y=50:w=118:h=58:color=0xF7FAFE:t=fill",
        f"drawtext={bold}:text='HOME':fontsize=22:fontcolor={lettering(home)}:x=107-tw/2:y=79-th/2",
        f"drawtext={bold}:text='AWAY':fontsize=22:fontcolor={lettering(away)}:x=335-tw/2:y=79-th/2",
    ]


def digits(score, goals):
    bold = f"fontfile={BOLD_FONT}" if BOLD_FONT.is_file() else "font='DejaVu Sans'"
    left, right = score.at(goals)
    size = 32 if max(left, right) < 10 else 26 if max(left, right) < 100 else 20
    return (
        f"drawtext={bold}:text='{left} - {right}':fontsize={size}:fontcolor=0x0A1929:"
        "x=221-tw/2:y=79-th/2"
    )


def overlay(score, index, replay, change_frame):
    parts = panel(score)
    if replay or change_frame <= 0:
        parts.append(digits(score, index))
    else:
        parts.append(digits(score, index - 1) + f":enable='lt(n,{change_frame})'")
        parts.append(digits(score, index) + f":enable='gte(n,{change_frame})'")
    return ",".join(parts)

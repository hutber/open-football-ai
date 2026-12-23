"""Lossless video cuts for reviewed involvements, snapped to closed GOP boundaries."""

import json
import re
import subprocess
import tempfile
from pathlib import Path

import av

from folders import clips_folder


# How far either side of a touch its cut may reach, in seconds.
CUT_REACH = 120


def cut_for(t, duration, cut=None):
    """Keep the original observation time independent of editable source boundaries."""
    if not 0 <= t < duration:
        raise ValueError("Invalid touch time")
    if cut is None:
        return [max(0, t - 4), min(duration, t + 3)]
    if not isinstance(cut, list) or len(cut) != 2 or any(type(n) not in (int, float) for n in cut):
        raise ValueError("Choose two cut points.")
    start, end = cut
    if (
        not max(0, t - CUT_REACH) <= start < end <= min(duration, t + CUT_REACH)
        or end - start < 0.09999
    ):
        raise ValueError(
            f"Keep the cut within {CUT_REACH} seconds of the touch and at least 0.1 seconds long."
        )
    return [start, end]


def windows(times, duration, edits=None):
    edits = edits or {}
    cuts = []
    for start, end in sorted(cut_for(t, duration, edits.get(t)) for t in times):
        if cuts and start <= cuts[-1][1]:
            cuts[-1][1] = max(cuts[-1][1], end)
        else:
            cuts.append([start, end])
    if not cuts:
        raise ValueError("Include at least one touch first.")
    return cuts


def boundaries(movie, video, cuts, duration):
    """Expand to keyframes. Re-merge nearby shots after expansion."""
    result = []
    for a, b in cuts:
        movie.seek(int(a / video.time_base), stream=video)
        start = None
        stop = duration
        for packet in movie.demux(video):
            if packet.pts is None or not packet.is_keyframe:
                continue
            pts = float(packet.pts * video.time_base)
            if start is None:
                start = pts
            if pts >= b:
                stop = pts
                break
        if start is None or start > a + 0.1:
            raise ValueError("Could not find the keyframe before this clip.")
        if result and result[-1][1] >= start:
            result[-1][1] = stop
        else:
            result.append([start, stop])
    return result


def remux(path, dest, cuts, duration):
    with (
        av.open(str(path)) as movie,
        av.open(dest, "w", format="mp4") as out,
    ):
        video = movie.streams.video[0]
        streams = [video, *movie.streams.audio[:1]]
        copied = {s.index: out.add_stream_from_template(s) for s in streams}
        times = boundaries(movie, video, cuts, duration)
        offset = 0
        last = {}
        for a, b in times:
            movie.seek(round(a / video.time_base), stream=video)
            first = True
            for packet in movie.demux(streams):
                if packet.pts is None or packet.dts is None:
                    continue
                scale = packet.time_base
                source = packet.stream.index
                pts = float(packet.pts * scale)
                if pts >= b - 1e-6:
                    if source == video.index and packet.is_keyframe:
                        break
                    continue
                if pts < a - 1e-6:
                    continue
                if first and source == video.index:
                    if not packet.is_keyframe:
                        raise ValueError("Cut did not start on a keyframe.")
                    first = False
                delta = round((offset - a) / scale)
                packet.pts += delta
                packet.dts += delta
                if source in last and packet.dts <= last[source]:
                    if source == video.index:
                        raise ValueError("Unexpected video timestamps.")
                    continue
                last[source] = packet.dts
                packet.stream = copied[source]
                out.mux(packet)
            if first:
                raise ValueError("No frames in cut.")
            offset += b - a
    return times


def has_sound(path):
    with av.open(str(path)) as movie:
        return bool(movie.streams.audio)


def render(pieces, dest, size, rate):
    """Re-encode cuts from different cameras to one format, then join them."""
    w, h = size
    picture = (
        f"fps={rate},scale={w}:{h}:force_original_aspect_ratio=decrease:force_divisible_by=2,"
        f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,setsar=1,format=yuv420p"
    )
    ffmpeg = ["ffmpeg", "-v", "error", "-nostdin", "-y"]
    with tempfile.TemporaryDirectory(dir=dest.parent, prefix=".reel-") as folder:
        work = Path(folder)
        for i, (path, start, end) in enumerate(pieces):
            sound = has_sound(path)
            cmd = ffmpeg + ["-ss", f"{start:.3f}", "-i", str(path)]
            if not sound:
                cmd += ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo"]
            cmd += ["-map", "0:v:0", "-map", "0:a:0" if sound else "1:a:0", "-t", f"{end - start:.3f}"]
            sound = "aresample=48000:async=1:first_pts=0,aformat=channel_layouts=stereo,apad"
            cmd += ["-vf", picture, "-af", sound]
            cmd += ["-shortest", "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-threads", "6"]
            cmd += ["-c:a", "pcm_s16le", "-map_metadata", "-1", str(work / f"{i:04d}.mkv")]
            subprocess.run(cmd, check=True)
        (work / "list.txt").write_text("".join(f"file {i:04d}.mkv\n" for i in range(len(pieces))))
        subprocess.run(
            ffmpeg
            + ["-f", "concat", "-safe", "1", "-i", "list.txt", "-c:v", "copy", "-c:a", "aac"]
            + ["-b:a", "192k", "-movflags", "+faststart", "-f", "mp4", str(dest)],
            check=True,
            cwd=work,
        )


def with_angles(preview, cuts, angles):
    """Follow each joined passage with the other cameras for the touches inside it."""
    pieces = []
    for start, end in cuts:
        pieces.append((preview, start, end))
        pieces.extend((path, a, b) for at, path, a, b in angles if start <= at <= end)
    return pieces


def export(source, preview, name, times, duration, edits=None, angles=(), size=None, rate=30):
    """Angles are (time within the touch's cut, camera file, start, end). Without any, stay lossless."""
    root = clips_folder(source.parent)
    folder = root / "Player highlights"
    if root.is_symlink() or folder.is_symlink():
        raise ValueError("Choose a match with a local Clips directory.")
    folder.mkdir(parents=True, exist_ok=True)
    slug = re.sub(r"[^A-Za-z0-9]+", "-", name).strip("-").lower() or "player"
    cuts = windows(times, duration, edits)
    base = f"{source.stem[:90]}-{slug[:45]}-touches"
    for i in range(1, 10000):
        path = folder / (base + ("" if i == 1 else f"-{i}") + ".mp4")
        metadata = path.with_suffix(".json")
        if metadata.exists() or metadata.is_symlink():
            continue
        try:
            f = path.open("xb")
        except FileExistsError:
            continue
        try:
            with f:
                if not angles:
                    spans = remux(preview, f, cuts, duration)
            if angles:
                spans = cuts
                try:
                    render(with_angles(preview, cuts, angles), path, size, rate)
                except subprocess.CalledProcessError as exc:
                    raise ValueError("Could not join the other camera angles.") from exc
            with metadata.open("x") as f:
                json.dump(
                    dict(
                        source=source.name,
                        player=name,
                        touches=sorted(times),
                        clips=spans,
                        cuts=[cut_for(t, duration, (edits or {}).get(t)) for t in sorted(times)],
                        angles=[dict(after=at, file=p.name, clip=[a, b]) for at, p, a, b in angles],
                    ),
                    f,
                    indent=2,
                )
            return path
        except Exception:
            path.unlink(missing_ok=True)
            raise
    raise ValueError("Too many exports with that name.")

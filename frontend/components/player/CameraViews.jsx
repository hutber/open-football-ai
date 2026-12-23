import { useEffect, useRef, useState } from "react";
import { Photo } from "../Shell";
import { stamp } from "../../lib/football";
import { MAX_VIEWS, clipAngles, hasCamera } from "../../lib/reviewClips.mjs";

// Every button switches its view on or off. `shown` is undefined on a card that is not playing.
export function CameraChoices({
  clip,
  duration,
  scope,
  cameras,
  shown,
  onToggle,
  onReel,
  compact = false,
}) {
  const angles = clipAngles(clip, duration, cameras);
  if (!angles.length) return null;
  const linked = angles.filter((a) => !a.extra);
  const multiple = linked.some((a) => a.t !== linked[0].t);
  const on = (angle) => !!shown && hasCamera(shown.keys, angle.key);
  const count = shown ? shown.keys.length + shown.match : 0;
  const full = count >= MAX_VIEWS;
  const only = count === 1;
  return (
    <div
      className={compact ? "cameraChoices compact" : "cameraChoices"}
      role="group"
      aria-label={"Camera angles for " + stamp(clip.t)}
    >
      <button
        type="button"
        aria-pressed={!!shown?.match}
        disabled={shown && (shown.match ? only : full)}
        title={
          !shown?.match
            ? "Show the match camera"
            : only
              ? "The match camera is the only view"
              : "Hide the match camera"
        }
        onClick={() => onToggle(null)}
      >
        {!compact && <Photo src={scope + "/event/" + clip.t} />}
        {compact ? "Match" : "Match camera"}
      </button>
      {angles.map((angle) => (
        <button
          type="button"
          key={angle.key}
          className={angle.extra ? "extraCamera" : undefined}
          aria-pressed={on(angle)}
          disabled={full && !on(angle)}
          title={
            full && !on(angle)
              ? "Four views at most. Switch one off first."
              : angle.file +
                " · " +
                stamp(angle.t) +
                (angle.extra ? " · Not picked as a close view of this touch" : "")
          }
          onClick={() => onToggle(angle)}
        >
          {!compact && !angle.extra && <Photo src={scope + angle.path + ".jpg"} />}
          <span>
            {angle.label}
            {multiple && !angle.extra && <time>{stamp(angle.t)}</time>}
          </span>
        </button>
      ))}
      {onReel && linked.length > 0 && (
        <button
          type="button"
          className="reelChoice"
          title="Choose which of these cameras follow the touch in the exported reel"
          onClick={onReel}
        >
          In reel…
        </button>
      )}
    </div>
  );
}

// Keep the match video as the clock and audio source. All the existing controls,
// including Repeat and frame stepping, can then keep using match timestamps.
export function CameraView({ video, scope, angle, resume, play, onFailure, style }) {
  const preview = useRef(null);
  const [loading, setLoading] = useState(true);
  const [start] = angle.cut;
  useEffect(() => {
    const match = video.current;
    const view = preview.current;
    function sync() {
      if (view.readyState < 1) return;
      const local = Math.max(0, Math.min(match.currentTime - start, view.duration));
      const paused =
        match.paused || match.seeking || match.readyState < 3 || match.currentTime < start;
      if (paused) view.pause();
      if (Math.abs(view.currentTime - local) > (paused ? 0.001 : 0.1)) view.currentTime = local;
      if (view.playbackRate !== match.playbackRate) view.playbackRate = match.playbackRate;
      if (!paused && view.paused && local < view.duration) view.play().catch(() => {});
    }
    const events = ["playing", "pause", "waiting", "seeking", "seeked", "ratechange", "timeupdate"];
    events.forEach((type) => match.addEventListener(type, sync));
    view.addEventListener("loadedmetadata", sync);
    sync();
    return () => {
      events.forEach((type) => match.removeEventListener(type, sync));
      view.removeEventListener("loadedmetadata", sync);
      view.pause();
    };
  }, [start, video]);
  return (
    <>
      <video
        className="cameraView"
        ref={preview}
        style={style}
        src={scope + angle.path + ".mp4"}
        aria-label={angle.label}
        muted
        playsInline
        preload="auto"
        onLoadedData={() => {
          setLoading(false);
          if (resume && !document.querySelector("dialog[open]")) play();
        }}
        onError={onFailure}
      />
      {loading && (
        <div id="loading" role="status" style={style}>
          Loading {angle.label}…
        </div>
      )}
    </>
  );
}

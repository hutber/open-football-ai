import { useState, useEffect, useMemo, useRef, useImperativeHandle } from "react";
import { Icon } from "../Icons";
import VideoScreen from "../VideoScreen";
import { stamp } from "../../lib/football";
import { draw } from "../../lib/overlay";
import { cutOf, clamp, lengthText, limits, useHold } from "../../lib/cuts";
import {
  MAX_VIEWS,
  cameraGrid,
  clipAngles,
  shownCameras,
  inChosenOrder,
} from "../../lib/reviewClips.mjs";
import { CameraChoices, CameraView } from "./CameraViews";
import CutEditor from "./CutEditor";

function Timeline({ player, duration, time, selected, jump, edit, watching }) {
  const press = useRef(null);
  const range = useRef(null);
  const [hover, setHover] = useState(null);
  function cancel() {
    clearTimeout(press.current?.timer);
    press.current = null;
  }
  useEffect(() => cancel, []);
  function down(e) {
    if (!selected || e.button !== 0 || !e.isPrimary) return;
    e.preventDefault();
    e.currentTarget.setPointerCapture(e.pointerId);
    const timer = setTimeout(() => {
      cancel();
      edit();
    }, 500);
    press.current = { id: e.pointerId, x: e.clientX, timer };
  }
  function at(e) {
    const r = range.current.getBoundingClientRect();
    return clamp((e.clientX - r.left - 6) / (r.width - 12), 0, 1) * duration;
  }
  function move(e) {
    if (watching && e.pointerType === "mouse") setHover(at(e));
    const p = press.current;
    if (!p || p.id !== e.pointerId) return;
    if (p.scrubbing || Math.abs(e.clientX - p.x) > 6) {
      clearTimeout(p.timer);
      p.scrubbing = true;
      jump(at(e));
    }
  }
  function up(e) {
    if (press.current?.id !== e.pointerId) return;
    cancel();
    jump(at(e));
  }
  return (
    <div
      id="timeline"
      title={
        watching
          ? undefined
          : selected
            ? "Hold to edit this clip · Click to seek the match"
            : "Seek the match"
      }
      onPointerDownCapture={down}
      onPointerMove={move}
      onPointerLeave={() => setHover(null)}
      onPointerUp={up}
      onLostPointerCapture={cancel}
      onPointerCancel={cancel}
      onContextMenu={(e) => {
        if (selected) e.preventDefault();
      }}
    >
      {hover !== null && (
        <span
          className="seekHint"
          aria-hidden="true"
          style={{ left: "clamp(32px, " + (hover / duration) * 100 + "%, 100% - 32px)" }}
        >
          {stamp(hover)}
        </span>
      )}
      <div id="marks">
        {player?.events
          .filter((e) => e.status !== "skip")
          .map((e) => (
            <i key={e.t} className={e.status} style={{ left: (e.t / duration) * 100 + "%" }} />
          ))}
      </div>
      <input
        type="range"
        aria-label="Match position"
        aria-valuetext={stamp(time)}
        id="seek"
        ref={range}
        min={0}
        value={time}
        max={duration}
        step=".01"
        style={{ "--at": (time / duration) * 100 + "%" }}
        onChange={(e) => jump(e.target.valueAsNumber)}
      />
    </div>
  );
}

// A zoomed strip under the match timeline, at the cut editor's scale, for fine scrubbing.
const FINE_SPAN = 40;
function FineTimeline({ duration, fps, time, cut, scrub }) {
  const span = Math.min(FINE_SPAN, duration);
  const drag = useRef(null);
  const [base, setBase] = useState(0);
  const start = clamp(base, 0, duration - span);
  useEffect(() => {
    if (drag.current) return;
    if (time < start) setBase(time - span / 2);
    else if (time > start + span) setBase(time - span * 0.1);
  }, [time, start, span]);
  const left = (t) => ((t - start) / span) * 100 + "%";
  const inside = (t) => t >= start && t <= start + span;
  function at(e) {
    const r = e.currentTarget.getBoundingClientRect();
    const t = start + clamp((e.clientX - r.left) / r.width, 0, 1) * span;
    return Math.round(t * fps) / fps;
  }
  function down(e) {
    if (!e.isPrimary || e.button !== 0) return;
    e.preventDefault();
    drag.current = e.pointerId;
    e.currentTarget.setPointerCapture(e.pointerId);
    scrub(at(e));
  }
  function move(e) {
    if (drag.current === e.pointerId) scrub(at(e));
  }
  function end() {
    drag.current = null;
  }
  const seconds = [];
  for (let s = Math.ceil(start); s <= start + span; s++) seconds.push(s);
  return (
    <div
      id="fineTimeline"
      title={"Drag to fine tune · " + span + " s view"}
      onPointerDown={down}
      onPointerMove={move}
      onPointerUp={end}
      onLostPointerCapture={end}
    >
      {cut && cut[1] > start && cut[0] < start + span && (
        <i
          className="fineCut"
          style={{
            left: left(Math.max(cut[0], start)),
            right: 100 - parseFloat(left(Math.min(cut[1], start + span))) + "%",
          }}
        />
      )}
      {seconds.map((s) => (
        <i key={s} className={s % 5 ? "fineTick" : "fineTick major"} style={{ left: left(s) }}>
          {s % 5 === 0 && <b>{stamp(s)}</b>}
        </i>
      ))}
      {inside(time) && <i className="fineHead" style={{ left: left(time) }} />}
    </div>
  );
}

function Clock({ time, jump }) {
  const [value, setValue] = useState(null);
  function confirm() {
    const text = value?.trim();
    if (text != null && /^\d+(:\d{1,2}){0,2}(\.\d+)?$/.test(text)) {
      jump(text.split(":").reduce((a, b) => a * 60 + Number(b), 0));
    }
    setValue(null);
  }
  return (
    <input
      aria-label="Go to time"
      title="Enter a time and press Enter"
      id="time"
      value={value ?? stamp(time)}
      onFocus={(e) => e.target.select()}
      onChange={(e) => setValue(e.target.value)}
      onBlur={confirm}
      onKeyDown={(e) => {
        if (e.key === "Enter") e.target.blur();
      }}
    />
  );
}

export default function Video({
  data,
  scope,
  player,
  video,
  controls,
  pending,
  picking = false,
  choose,
  selected,
  passage,
  camera,
  clips = [],
  select,
  trim,
  saveStatus,
  download,
  reel,
  busy,
  setNear,
  setError,
  fullWidth,
  toggleFullWidth,
  onClose,
  startAt = 0,
}) {
  const watching = !!onClose;
  const screen = useRef(null);
  const canvas = useRef(null);
  const [playing, setPlaying] = useState(false);
  const [repeat, setRepeat] = useState(false);
  const [muted, setMuted] = useState(false);
  const [editing, setEditing] = useState(false);
  const [screenHeight, setScreenHeight] = useState(null);
  const resizing = useRef(null);
  useEffect(() => {
    const stored = Number(localStorage.getItem("touchline.screenHeight"));
    if (stored > 0) setScreenHeight(stored);
  }, []);
  const [time, setTime] = useState(0);
  const [loaded, setLoaded] = useState(false);
  const [failed, setFailed] = useState(false);
  const { duration, width, height } = data;
  const cut = selected && cutOf(selected, duration);
  const bounds = selected && limits(selected, duration);
  const clip = passage || selected;
  // A clip of several touches has one cut per touch, so Edit cut opens the touch being watched.
  const gap = (e) => {
    const [a, b] = cutOf(e, duration);
    return Math.max(a - time, time - b, 0) + Math.abs(e.t - time) / 1000;
  };
  const touch = !selected && passage?.touches.reduce((a, b) => (gap(b) < gap(a) ? b : a));
  const editable = cut || (touch && cutOf(touch, duration));
  // Each camera of the clip is switched on or off. Several share the screen in a grid.
  const picked = shownCameras(camera);
  const views = inChosenOrder(picked.keys, clipAngles(clip, duration, data.cameras));
  const showMatch = !views.length || picked.match;
  const sideBySide = views.length + showMatch > 1;
  const { columns, rows } = cameraGrid(views.length + showMatch);
  const cell = (i) =>
    sideBySide
      ? {
          left: ((i % columns) * 100) / columns + "%",
          top: (Math.floor(i / columns) * 100) / rows + "%",
          width: 100 / columns + "%",
          height: 100 / rows + "%",
        }
      : undefined;
  const ratio = sideBySide ? (columns * width) / (rows * height) : width / height;
  // One other camera on its own replaces the picture and plays its own cut.
  const angle = !showMatch && views.length === 1 ? views[0] : null;
  const hidden = showMatch ? cell(0) : sideBySide ? { visibility: "hidden" } : undefined;
  const reelTouch = [selected, touch, ...(passage?.touches || [])].find((e) => e?.angles?.length);
  const playback = angle?.cut || passage?.cut || cut;
  const currentClip = !playback && clips.find(({ cut: [a, b] }) => a <= time && time <= b);
  const [clipStart, clipEnd] = playback || [];
  useEffect(() => {
    if (clipEnd == null) setRepeat(false);
  }, [clipEnd]);
  const segments = useMemo(
    () => [...(player?.runs || [])].reverse().sort((a, b) => !!a.seed.profile - !!b.seed.profile),
    [player?.runs],
  );
  const drawing = { width, height };
  function update() {
    const t = video.current.currentTime;
    setTime(t);
    if (watching) return;
    setNear(player?.events.find((e) => Math.abs(e.t - t) < 0.8)?.t ?? null);
    draw(video.current, canvas.current, drawing, player, pending, segments);
  }
  // Draw the overlay at playback speed without rendering the React tree on every frame.
  useEffect(() => {
    if (watching) return;
    const movie = video.current;
    const overlay = canvas.current;
    let frame;
    function checkEnd() {
      if (movie.paused || clipEnd == null || movie.currentTime < clipEnd) return;
      // Playing on from beyond the cut is free viewing, not the end of the clip.
      if (editing && movie.currentTime > clipEnd + 0.5) return;
      if (repeat) {
        movie.currentTime = clipStart;
      } else {
        movie.pause();
        if (movie.currentTime - clipEnd > 0.01) movie.currentTime = clipEnd;
      }
    }
    function paint() {
      checkEnd();
      draw(movie, overlay, { width, height }, player, pending, segments);
      if (!movie.paused) frame = requestAnimationFrame(paint);
    }
    // Keep the clip bounded when the browser suspends animation frames in a background tab.
    movie.addEventListener("timeupdate", checkEnd);
    paint();
    return () => {
      cancelAnimationFrame(frame);
      movie.removeEventListener("timeupdate", checkEnd);
    };
  }, [
    playing,
    clipStart,
    clipEnd,
    repeat,
    editing,
    player,
    pending,
    segments,
    width,
    height,
    video,
    watching,
  ]);
  function sizeScreen(h) {
    const next = Math.round(clamp(h, 160, screen.current.clientWidth / ratio));
    setScreenHeight(next);
    localStorage.setItem("touchline.screenHeight", next);
  }
  function resetScreen() {
    setScreenHeight(null);
    localStorage.removeItem("touchline.screenHeight");
  }
  function resizeDown(e) {
    if (!e.isPrimary || e.button !== 0) return;
    e.preventDefault();
    resizing.current = {
      id: e.pointerId,
      y: e.clientY,
      h: video.current.parentElement.clientHeight,
    };
    e.currentTarget.setPointerCapture(e.pointerId);
  }
  function resizeMove(e) {
    const d = resizing.current;
    if (d?.id === e.pointerId) sizeScreen(d.h + e.clientY - d.y);
  }
  function resizeKey(e) {
    if (e.key !== "ArrowUp" && e.key !== "ArrowDown") return;
    e.preventDefault();
    e.stopPropagation();
    sizeScreen(video.current.parentElement.clientHeight + (e.key === "ArrowUp" ? -24 : 24));
  }
  function seek(t) {
    video.current.pause();
    video.current.currentTime = clamp(t, 0, duration - 0.001);
    update();
  }
  function clearClip() {
    setRepeat(false);
    select(null);
    setEditing(false);
    choose(null);
  }
  // While a cut is being edited the playhead roams freely, so the editor stays open.
  function jump(t) {
    if (!watching && !editing) clearClip();
    seek(t);
  }
  function skip(delta) {
    const movie = video.current;
    const target = clamp(movie.currentTime + delta, 0, duration - 0.001);
    if (!watching) {
      if (playback && !editing && (target < clipStart || target >= clipEnd)) clearClip();
      else if (pending) choose(null);
    }
    movie.currentTime = target;
    update();
  }
  function play() {
    video.current.play().catch((e) => {
      if (e.name !== "AbortError") setError(e.message);
    });
  }
  function toggle() {
    const movie = video.current;
    if (!movie.paused) return movie.pause();
    if (playback && (movie.currentTime < playback[0] || movie.currentTime >= playback[1] - 0.06))
      movie.currentTime = playback[0];
    play();
  }
  function restartClip() {
    video.current.currentTime = clipStart;
    play();
  }
  function start() {
    if (watching) {
      if (startAt) video.current.currentTime = startAt;
      return;
    }
    const focus =
      pending ||
      player?.events.find((e) => e.status === "keep" && e.seed && Math.abs(e.seed.t - e.t) < 0.2) ||
      player?.events.find((e) => e.status === "keep") ||
      player?.reference;
    seek(focus?.t || 0);
  }
  function edit() {
    video.current.pause();
    if (touch) select(touch.t);
    else if (angle) select(selected.t);
    setEditing(true);
  }
  function reveal() {
    const node = screen.current;
    if (node && !document.fullscreenElement)
      node.scrollIntoView({ block: node.clientHeight > window.innerHeight ? "end" : "nearest" });
  }
  useEffect(() => {
    if (clip) reveal();
  }, [editing, clip?.t, angle?.key]);
  useEffect(() => {
    if (watching) {
      screen.current.focus({ preventScroll: true });
      reveal();
    }
  }, [watching]);
  function replay(event, editCut = false) {
    choose(null);
    select(event.touches ? event : event.t);
    setEditing(editCut);
    seek(cutOf(event, duration)[0]);
    reveal();
    if (!editCut) play();
  }
  function showCameras(target, keys, match) {
    const movie = video.current;
    const single =
      !match && keys.length === 1
        ? clipAngles(target, duration, data.cameras).find((a) => a.key === keys[0])
        : null;
    const sameClip = target.t === clip?.t;
    const [a, b] = single?.cut || cutOf(target, duration);
    const restart = !sameClip || movie.currentTime < a || movie.currentTime >= b - 0.06;
    // The match is paused while a requested camera is still being prepared.
    const loading = camera?.resume && screen.current.querySelector(".cameraView")?.readyState < 2;
    const resume = restart || !movie.paused || loading;
    const same = single && single.key === angle?.key && sameClip;
    choose(null);
    setEditing(false);
    if (restart) seek(a);
    if (single && !same) movie.pause();
    select({
      ...(target.touches ? target : { t: target.t }),
      camera: keys.length ? { keys, match, resume } : null,
    });
    if (resume && (!single || same)) play();
    reveal();
  }
  // `next` is a camera of the clip, or null for the match camera. One view always stays on.
  function toggleCamera(target, next) {
    const sameClip = target.t === clip?.t;
    let keys = sameClip ? views.map((v) => v.key) : [];
    let match = sameClip ? showMatch : true;
    if (!next) match = !match;
    else if (keys.includes(next.key)) keys = keys.filter((key) => key !== next.key);
    else if (keys.length + match < MAX_VIEWS) keys = [...keys, next.key];
    else return;
    showCameras(target, keys, match || !keys.length);
  }
  // The angles badge on a card: the match camera with the touch's close views beside it.
  function showAngles(event) {
    const keys = clipAngles(event, duration).map((a) => a.key);
    showCameras(event, keys.slice(0, MAX_VIEWS - 1), true);
  }
  useImperativeHandle(controls, () => ({
    replay,
    toggleCamera,
    showAngles,
    downloadLayout: views.length ? { showMatch, views, cut: playback } : null,
  }));
  function toggleRepeat() {
    setRepeat(!repeat);
    if (repeat) return;
    if (currentClip) {
      replay(currentClip.touches.length === 1 ? currentClip.touches[0] : currentClip);
    } else if (playback && video.current.paused) {
      restartClip();
    }
  }
  function extend(delta) {
    if (!cut) return jump(video.current.currentTime + delta);
    if (angle) select(selected.t);
    const [a, b] = cut;
    const next =
      delta < 0 ? [Math.max(bounds[0], a + delta), b] : [a, Math.min(bounds[1], b + delta)];
    trim(next);
    seek(delta < 0 ? next[0] : Math.max(next[0], next[1] - 1 / data.fps));
  }
  function point({ t, x, y }) {
    choose({
      t,
      x: Math.floor(x * width),
      y: Math.floor(y * height),
    });
  }
  useEffect(() => {
    function key(e) {
      if (document.querySelector("dialog[open]")) return;
      if (watching && e.key === "Escape" && !document.fullscreenElement) {
        onClose();
        return;
      }
      const onTimeline = watching && e.target.id === "seek";
      if (!data.ready || (!onTimeline && e.target.matches("input,select,button,a,[role=slider]")))
        return;
      if (e.code === "Space") {
        e.preventDefault();
        toggle();
      }
      if (e.key === "ArrowLeft" || e.key === "ArrowRight") {
        e.preventDefault();
        const t =
          video.current.currentTime +
          (e.key === "ArrowLeft" ? -1 : 1) * (watching ? 5 : 1 / data.fps);
        if (angle && (t < clipStart || t >= clipEnd)) jump(t);
        else if (selected || angle) seek(t);
        else jump(t);
      }
    }
    document.addEventListener("keydown", key);
    return () => document.removeEventListener("keydown", key);
  });
  const handlers = useHold(toggle, selected ? edit : null);
  return (
    <section
      id="player"
      ref={screen}
      className={
        (watching ? "matchViewer" : selected ? "inspecting" : "") + (screenHeight ? " sized" : "")
      }
      style={screenHeight ? { "--screenHeight": screenHeight + "px" } : undefined}
      tabIndex={watching ? -1 : undefined}
      aria-label={watching ? "Match player" : undefined}
    >
      <VideoScreen
        video={video}
        style={{ aspectRatio: ratio, "--ratio": ratio }}
        onSingle={picking ? point : toggle}
        onSkip={skip}
      >
        <video
          id="movie"
          ref={video}
          style={hidden}
          autoPlay={watching}
          aria-label={data.filename}
          preload="metadata"
          playsInline
          src={data.ready ? scope + "/media" : undefined}
          onLoadedMetadata={start}
          onLoadedData={() => {
            setLoaded(true);
            update();
          }}
          onError={() => setFailed(true)}
          onTimeUpdate={update}
          onPlay={() => {
            if (!watching) choose(null);
            setPlaying(true);
          }}
          onPause={() => {
            setPlaying(false);
            update();
          }}
          onEnded={() => {
            if (repeat && playback && video.current.ended) restartClip();
          }}
          onSeeked={update}
        />
        {!watching && (
          <canvas
            id="overlay"
            className={picking ? "picking" : undefined}
            ref={canvas}
            width={width}
            height={height}
            style={hidden}
          />
        )}
        {views.map((view, i) => (
          <CameraView
            key={view.key}
            {...{ video, scope, play }}
            angle={view}
            resume={angle ? camera.resume : undefined}
            style={sideBySide ? cell(i + showMatch) : undefined}
            onFailure={() => {
              const keys = views.map((v) => v.key).filter((key) => key !== view.key);
              select({
                ...(passage || { t: clip.t }),
                camera: keys.length ? { keys, match: showMatch } : null,
              });
              setError("Could not load " + view.label + ". It has been switched off.");
            }}
          />
        ))}
        {(!loaded || failed) && (
          <div id="loading">
            {failed
              ? "Playback failed. Open this page in a browser with H.264 support."
              : data.ready
                ? "Loading match…"
                : data.error || data.message || "Preparing match…"}
          </div>
        )}
        {watching && (
          <button className="closeMatch" onClick={onClose} title="Close player (Esc)">
            <Icon name="x" /> Close player
          </button>
        )}
      </VideoScreen>
      {!watching && (
        <div
          id="screenResize"
          role="separator"
          aria-orientation="horizontal"
          aria-label="Resize video"
          tabIndex={0}
          title="Drag to resize the video · Double-click to reset"
          onPointerDown={resizeDown}
          onPointerMove={resizeMove}
          onPointerUp={() => (resizing.current = null)}
          onLostPointerCapture={() => (resizing.current = null)}
          onDoubleClick={resetScreen}
          onKeyDown={resizeKey}
        />
      )}
      <div className="controls" inert={watching && (!data.ready || failed)}>
        {editing && selected ? (
          <CutEditor
            key={selected.t}
            event={selected}
            {...{ scope, data, busy, time, trim, seek, saveStatus }}
            close={() => setEditing(false)}
          />
        ) : (
          <>
            <Timeline {...{ player, duration, time, selected, jump, edit, watching }} />
            {!watching && (
              <FineTimeline
                {...{ duration, time }}
                fps={data.fps}
                cut={playback}
                scrub={(t) => (playback ? seek(t) : jump(t))}
              />
            )}
          </>
        )}
        <div className="line">
          <button
            className="icon"
            id="play"
            aria-label={playing ? "Pause" : "Play"}
            title="Play or pause (space)"
            {...handlers}
          >
            <Icon name={playing ? "pauseIcon" : "playIcon"} />
          </button>
          <button
            className="icon jump"
            id="back"
            title={cut ? "Start the selected clip 5 seconds earlier" : "Back five seconds"}
            disabled={!!cut && (busy || cut[0] <= bounds[0] + 0.00001)}
            onClick={() => extend(-5)}
          >
            −5
          </button>
          <button
            className="icon jump"
            id="forward"
            title={cut ? "End the selected clip 5 seconds later" : "Forward five seconds"}
            disabled={!!cut && (busy || cut[1] >= bounds[1] - 0.00001)}
            onClick={() => extend(5)}
          >
            +5
          </button>
          {!watching && (
            <button
              type="button"
              id="repeatClip"
              aria-label="Repeat clip"
              aria-pressed={repeat}
              title={
                repeat
                  ? "Turn off repeat"
                  : playback || currentClip
                    ? "Repeat this clip"
                    : "Repeat the next clip you select"
              }
              onClick={toggleRepeat}
            >
              <Icon name="repeat" />
              <span>Repeat</span>
            </button>
          )}
          <Clock time={time} jump={jump} />
          <span className="length">
            / <span id="duration">{stamp(duration)}</span>
          </span>
          {editable && !editing && (
            <button
              id="editCut"
              className="flat"
              aria-label="Edit cut"
              title="Edit this clip or hold the timeline"
              onClick={edit}
            >
              <Icon name="scissors" />
              <span>Edit cut · {lengthText(editable)}</span>
            </button>
          )}
          {download && (
            <button
              id="downloadClip"
              title={sideBySide ? "Download the visible camera grid" : "Download clip"}
              aria-label="Download clip"
              disabled={!loaded}
              onClick={() => download(passage || selected)}
            >
              <Icon name="download" />
              <span>Download clip</span>
            </button>
          )}
          <select
            aria-label="Playback speed"
            id="speed"
            defaultValue="1"
            onChange={(e) => (video.current.playbackRate = Number(e.target.value))}
          >
            {[0.25, 0.5, 1, 1.5, 2].map((n) => (
              <option key={n} value={n}>
                {n}×
              </option>
            ))}
          </select>
          {toggleFullWidth && (
            <button
              type="button"
              className="icon"
              id="fullWidth"
              aria-label="Full width"
              aria-pressed={!!fullWidth}
              title={
                fullWidth
                  ? "Show touch review beside the video"
                  : "Use the full width and move touch review below"
              }
              onClick={toggleFullWidth}
            >
              <Icon name="widen" />
            </button>
          )}
          <button
            className="icon"
            id="volume"
            title="Mute or unmute"
            onClick={() => {
              video.current.muted = !muted;
              setMuted(!muted);
            }}
          >
            <Icon name={muted ? "silent" : "sound"} />
          </button>
          <button
            className="icon"
            id="full"
            title="Full screen"
            onClick={() =>
              document.fullscreenElement
                ? document.exitFullscreen()
                : screen.current.requestFullscreen()
            }
          >
            <Icon name="expand" />
          </button>
        </div>
      </div>
      {clip && (
        <CameraChoices
          {...{ clip, duration, scope }}
          cameras={data.cameras}
          shown={{ match: showMatch, keys: views.map((v) => v.key) }}
          onToggle={(next) => toggleCamera(clip, next)}
          onReel={reel && reelTouch ? () => reel(reelTouch.t) : undefined}
        />
      )}
    </section>
  );
}

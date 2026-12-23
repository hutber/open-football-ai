import { useRef, useState, useEffect } from "react";
import { Icon } from "../Icons";
import { stamp } from "../../lib/football";
import { cutOf, limits, clamp, precise, lengthText, CUT_REACH } from "../../lib/cuts";
function paintStrip(canvas, strip) {
  const film = canvas.parentElement;
  if (!film.clientWidth || !strip?.naturalWidth) return;
  const cx = canvas.getContext("2d");
  const w = (canvas.width = film.clientWidth * 2),
    h = (canvas.height = film.clientHeight * 2);
  const count = w < 1100 ? 6 : 12,
    tile = w / count,
    sw = strip.naturalWidth / 12,
    sh = strip.naturalHeight;
  const scale = Math.max(tile / sw, h / sh);
  for (let i = 0; i < count; i++) {
    const start = (Math.floor(((i + 0.5) * 12) / count) + 0.5) * sw;
    cx.drawImage(
      strip,
      start - tile / scale / 2,
      (sh - h / scale) / 2,
      tile / scale,
      h / scale,
      i * tile,
      0,
      Math.ceil(tile),
      h,
    );
  }
}
export function Frames({ src }) {
  const ref = useRef(null);
  const [status, setStatus] = useState("Loading frames…");
  useEffect(() => {
    const canvas = ref.current;
    const strip = new Image();
    const paint = () => paintStrip(canvas, strip);
    const observer = new ResizeObserver(paint);
    observer.observe(canvas.parentElement);
    strip.onload = () => {
      paint();
      setStatus("");
    };
    strip.onerror = () => setStatus("Frames unavailable");
    strip.src = src;
    return () => {
      observer.disconnect();
      strip.onload = strip.onerror = null;
    };
  }, [src]);
  return (
    <>
      <canvas id="cutFrames" aria-hidden="true" ref={ref} />
      {status && <span id="stripLoading">{status}</span>}
    </>
  );
}

export default function CutEditor({
  event,
  data,
  scope,
  busy,
  time,
  trim,
  seek,
  close,
  saveStatus,
}) {
  const drag = useRef(null);
  const [wide, setWide] = useState(false);
  const [preview, setPreview] = useState(null);
  const saved = cutOf(event, data.duration);
  const minRadius =
    [12, 20].find((r) => saved[0] >= event.t - r + 2 && saved[1] <= event.t + r - 2) || 30;
  const radius = wide ? 30 : minRadius;
  // The cut may reach further than the timeline shows, so the view scrolls along the match.
  const [min, max] = limits(event, data.duration);
  const reach = CUT_REACH - radius;
  const [middle, setMiddle] = useState(() =>
    saved[0] >= event.t - 30 && saved[1] <= event.t + 30
      ? event.t
      : Math.round((saved[0] + saved[1]) / 2),
  );
  const bound = (c) =>
    Number(
      clamp(
        c,
        Math.max(event.t - reach, Math.min(event.t, radius)),
        Math.min(event.t + reach, Math.max(event.t, data.duration - radius)),
      ).toFixed(3),
    );
  const centre = bound(middle);
  const lo = Math.max(0, centre - radius),
    hi = Math.min(data.duration, centre + radius);
  const src =
    scope +
    "/filmstrip/" +
    data.active.id +
    "/" +
    event.t +
    "/" +
    radius +
    (centre === event.t ? "" : "/" + centre);
  const cut = preview || saved;
  const [start, end] = cut;
  const position = (t) => clamp((100 * (t - lo)) / (hi - lo), 0, 100) + "%";
  function moved([a, b], part, step) {
    if (part === "in") return [clamp(a + step, min, b - 0.1), b];
    if (part === "out") return [a, clamp(b + step, a + 0.1, max)];
    const offset = clamp(step, min - a, max - b);
    return [Math.max(min, a + offset), Math.min(max, b + offset)];
  }
  function viewEdge([a, b], part) {
    seek(part === "out" ? Math.max(a, b - 1 / data.fps) : a);
  }
  function begin(e) {
    if (!e.isPrimary || e.button !== 0 || busy) return;
    e.preventDefault();
    const rect = e.currentTarget.getBoundingClientRect();
    const hit = e.target.closest("[data-part]")?.dataset.part;
    const part = hit === "scrub" ? undefined : hit;
    drag.current = {
      part,
      id: e.pointerId,
      cut: saved,
      x: e.clientX,
      at: e.clientX,
      shift: 0,
      rect,
      unit: (hi - lo) / rect.width,
    };
    e.currentTarget.setPointerCapture(e.pointerId);
    seek(time);
  }
  function scrub(e, d) {
    seek(lo + clamp(e.clientX - d.rect.left, 0, d.rect.width) * d.unit);
  }
  function move(e) {
    const d = drag.current;
    if (!d || d.id !== e.pointerId) return;
    if (!d.part) return scrub(e, d);
    d.at = e.clientX;
    drop(d);
  }
  function drop(d) {
    const seconds = (d.at - d.x) * d.unit + d.shift;
    if (!d.next && Math.abs(d.at - d.x) < 2) return;
    d.next = moved(d.cut, d.part, Math.round(seconds * data.fps) / data.fps);
    setPreview(d.next);
    viewEdge(d.next, d.part);
  }
  // Holding a drag at either end scrolls the timeline half a view at a time.
  const scroll = useRef(null);
  scroll.current = () => {
    const d = drag.current;
    if (!d?.part) return;
    const edge = Math.min(28, d.rect.width / 8);
    const way = d.at > d.rect.right - edge ? 1 : d.at < d.rect.left + edge ? -1 : 0;
    const next = bound(centre + way * (radius / 2));
    if (!way || next === centre) return;
    d.shift += Math.max(0, next - radius) - lo;
    setMiddle(next);
    drop(d);
  };
  useEffect(() => {
    const timer = setInterval(() => scroll.current(), 450);
    return () => clearInterval(timer);
  }, []);
  function cancel() {
    drag.current = null;
    setPreview(null);
  }
  function finish(e) {
    const d = drag.current;
    if (!d || d.id !== e.pointerId) return;
    cancel();
    if (d.next) trim(d.next);
    else if (d.part === "in" || d.part === "out") viewEdge(d.cut, d.part);
    else scrub(e, d);
  }
  function step(e) {
    const part = e.target.dataset.part;
    if (busy || !part || !["ArrowLeft", "ArrowRight"].includes(e.key)) return;
    e.preventDefault();
    e.stopPropagation();
    const delta = (e.key === "ArrowLeft" ? -1 : 1) * (e.shiftKey ? 1 : 1 / data.fps);
    const next = moved(saved, part, delta);
    viewEdge(next, part);
    trim(next);
  }
  function reset() {
    setWide(false);
    setMiddle(event.t);
    trim(null);
    seek(Math.max(0, event.t - 4));
  }
  return (
    <div id="cutEditor">
      <div className="cutTop line">
        <strong>
          <Icon name="scissors" /> Edit cut <span id="cutAt">{stamp(event.t)}</span>
        </strong>
        <span id="cutLength">{lengthText(cut)}</span>
        <span id="cutStatus" role="status">
          {saveStatus || (event.cut ? "Saved" : "")}
        </span>
        <button id="cutReset" disabled={busy || !event.cut} onClick={reset}>
          Reset
        </button>
        <button id="cutDone" className="secondary" onClick={close}>
          Done
        </button>
      </div>
      <div
        id="film"
        style={{ "--left": position(start), "--right": position(end) }}
        onPointerDown={begin}
        onPointerMove={move}
        onPointerUp={finish}
        onLostPointerCapture={cancel}
        onKeyDown={step}
      >
        <Frames key={src} src={src} />
        {[
          ["cutWindow", "move", "Move clip", start, min, max - (end - start)],
          ["cutIn", "in", "Clip start", start, min, end - 0.1],
          ["cutOut", "out", "Clip end", end, start + 0.1, max],
        ].map(([id, part, label, t, min, max]) => (
          <div
            key={id}
            id={id}
            className={part === "move" ? "" : "cutHandle"}
            tabIndex="0"
            role="slider"
            aria-label={label}
            data-part={part}
            aria-valuemin={min}
            aria-valuemax={max}
            aria-valuenow={t}
            aria-valuetext={precise(t)}
          >
            {part === "move" && <span className="cutGrip" />}
          </div>
        ))}
        {event.t >= lo && event.t <= hi && <i id="cutTouch" style={{ left: position(event.t) }} />}
        <i id="cutPlayhead" data-part="scrub" style={{ left: position(time) }} />
      </div>
      <div className="cutTimes">
        <span>
          Start <b id="cutStart">{precise(start)}</b>
        </span>
        <button
          id="cutScale"
          title="Change timeline scale"
          disabled={minRadius === 30}
          onClick={() => setWide(!wide)}
        >
          {lengthText([lo, hi])} view
        </button>
        <span>
          End <b id="cutEnd">{precise(end)}</b>
        </span>
      </div>
    </div>
  );
}

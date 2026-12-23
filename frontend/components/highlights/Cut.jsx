import { useRef, useState } from "react";
import { Icon } from "../Icons";
import { Frames } from "../player/CutEditor";
import { clamp, lengthText, precise } from "../../lib/cuts";

const FPS = 30;

// Trim one camera view of a highlight inside the footage kept around its automatic cut.
export default function Cut({
  title,
  strip,
  view,
  time,
  busy,
  status,
  commit,
  reset,
  seek,
  setMarker,
}) {
  const drag = useRef(null);
  const [preview, setPreview] = useState(null);
  const [lo, hi] = view.range;
  const cut = preview || view.window;
  const [start, end] = cut;
  const edited = view.window.some((t, i) => t !== view.original[i]);
  const position = (t) => clamp((100 * (t - lo)) / (hi - lo), 0, 100) + "%";
  function moved([a, b], part, step) {
    if (part === "in") return [clamp(a + step, lo, b - 0.1), b];
    if (part === "out") return [a, clamp(b + step, a + 0.1, hi)];
    const offset = clamp(step, lo - a, hi - b);
    return [Math.max(lo, a + offset), Math.min(hi, b + offset)];
  }
  const edge = ([a, b], part) => seek(part === "out" ? Math.max(a, b - 1 / FPS) : a);
  function begin(e) {
    if (!e.isPrimary || e.button !== 0) return;
    e.preventDefault();
    const rect = e.currentTarget.getBoundingClientRect();
    const part = busy ? undefined : e.target.closest("[data-part]")?.dataset.part;
    drag.current = { part, id: e.pointerId, cut: view.window, x: e.clientX, rect };
    drag.current.unit = (hi - lo) / rect.width;
    e.currentTarget.setPointerCapture(e.pointerId);
  }
  const scrub = (e, d) => seek(lo + clamp(e.clientX - d.rect.left, 0, d.rect.width) * d.unit);
  function move(e) {
    const d = drag.current;
    if (!d || d.id !== e.pointerId) return;
    if (!d.part) return scrub(e, d);
    const dx = e.clientX - d.x;
    if (!d.next && Math.abs(dx) < 2) return;
    d.next = moved(d.cut, d.part, Math.round(dx * d.unit * FPS) / FPS);
    setPreview(d.next);
    edge(d.next, d.part);
  }
  function cancel() {
    drag.current = null;
    setPreview(null);
  }
  function finish(e) {
    const d = drag.current;
    if (!d || d.id !== e.pointerId) return;
    cancel();
    if (d.next) commit(d.next);
    else if (d.part === "in" || d.part === "out") edge(d.cut, d.part);
    else scrub(e, d);
  }
  function nudge(part, step) {
    const next = moved(view.window, part, step);
    edge(next, part);
    commit(next);
  }
  function key(e) {
    const part = e.target.dataset.part;
    if (busy || !part || !["ArrowLeft", "ArrowRight"].includes(e.key)) return;
    e.preventDefault();
    e.stopPropagation();
    nudge(part, (e.key === "ArrowLeft" ? -1 : 1) * (e.shiftKey ? 1 : 1 / FPS));
  }
  const steps = (part, label) => (
    <span className="cutSteps" role="group" aria-label={label}>
      {[-5, -1, 1, 5].map((n) => (
        <button
          key={n}
          disabled={
            busy ||
            (part === "in"
              ? n < 0
                ? start <= lo
                : start >= end - 0.1
              : n < 0
                ? end <= start + 0.1
                : end >= hi)
          }
          title={
            (part === "in" ? "Start " : "End ") +
            Math.abs(n) +
            " s " +
            (n < 0 ? "earlier" : "later")
          }
          onClick={() => nudge(part, n)}
        >
          {n > 0 ? "+" + n : "−" + -n}
        </button>
      ))}
    </span>
  );
  return (
    <div id="cutEditor" className="highlightCut">
      <div className="cutTop line">
        <strong>
          <Icon name="scissors" /> {title}
        </strong>
        <span id="cutLength">{lengthText(cut)}</span>
        <span id="cutStatus" role="status">
          {status || (edited ? "Edited" : "Automatic cut")}
        </span>
        {setMarker && (
          <button
            disabled={busy || time < start || time > end}
            title="Change the score at the frame shown in the player"
            onClick={() => setMarker(Math.round(time * FPS) / FPS)}
          >
            Goal goes in here
          </button>
        )}
        <button id="cutReset" disabled={busy || !edited} onClick={reset}>
          Reset
        </button>
      </div>
      <div
        id="film"
        style={{ "--left": position(start), "--right": position(end) }}
        onPointerDown={begin}
        onPointerMove={move}
        onPointerUp={finish}
        onLostPointerCapture={cancel}
        onKeyDown={key}
      >
        <Frames key={strip} src={strip} />
        {[
          ["cutWindow", "move", "Move clip", start, lo, hi - (end - start)],
          ["cutIn", "in", "Clip start", start, lo, end - 0.1],
          ["cutOut", "out", "Clip end", end, start + 0.1, hi],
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
        <i id="cutTouch" style={{ left: position(view.marker) }} />
        <i id="cutPlayhead" style={{ left: position(time) }} />
      </div>
      <div className="cutTimes">
        <span>
          Start <b id="cutStart">{precise(start)}</b>
          {steps("in", "Move the start")}
        </span>
        <span>{lengthText([lo, hi])} of footage</span>
        <span>
          {steps("out", "Move the end")}
          End <b id="cutEnd">{precise(end)}</b>
        </span>
      </div>
    </div>
  );
}

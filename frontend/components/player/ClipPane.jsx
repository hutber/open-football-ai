import { useRef, useState } from "react";
import { clamp } from "../../lib/cuts";

// While dragging, crop the original still locally. The server renders the precise
// preview (including tracking overlays) once the user releases the pointer.
function LiveCrop({ source, index, columns, rows, width, height, scale, centre }) {
  const left = (1 - width) / 2;
  const top = (1 - height) / 2;
  const x = (index % columns) + left + centre[0] * width;
  const y = Math.floor(index / columns) + top + centre[1] * height;
  return (
    <div className="liveCrop" style={{ inset: top * 100 + "% " + left * 100 + "%" }}>
      <img
        src={source}
        alt=""
        draggable={false}
        style={{
          width: (100 * columns * scale) / width + "%",
          height: (100 * rows * scale) / height + "%",
          left: 50 - (100 * x * scale) / width + "%",
          top: 50 - (100 * y * scale) / height + "%",
        }}
      />
    </div>
  );
}

export default function ClipPane({
  index,
  label,
  active,
  picking,
  disabled,
  ready,
  original,
  framing,
  columns,
  rows,
  settings: { zoom, pan },
  select,
  onPan,
}) {
  const drag = useRef(null);
  const [draft, setDraft] = useState(null);
  const [cx, cy, width, height] = framing || [0.5, 0.5, 1, 1];
  const scale = 1 + zoom / 100;
  const margin = 0.5 / scale;
  const bound = (v) => clamp(v, margin, 1 - margin);
  const movable = zoom > 0 && !picking && !disabled && !!framing && (ready || !!pan);
  const centre = draft || (!ready && zoom > 0 && !picking && pan?.map(bound));
  function start(e) {
    if (!movable || !e.isPrimary || e.button !== 0) return;
    e.currentTarget.setPointerCapture(e.pointerId);
    const rect = e.currentTarget.getBoundingClientRect();
    drag.current = {
      id: e.pointerId,
      x: e.clientX,
      y: e.clientY,
      start: pan ? pan.map(bound) : [cx, cy],
      w: width * rect.width * scale,
      h: height * rect.height * scale,
    };
    if (!active) select(e);
  }
  function move(e) {
    const d = drag.current;
    if (!d || d.id !== e.pointerId) return;
    const dx = e.clientX - d.x,
      dy = e.clientY - d.y;
    if (!d.moved && Math.hypot(dx, dy) < 3) return;
    d.moved = true;
    const next = [bound(d.start[0] - dx / d.w), bound(d.start[1] - dy / d.h)];
    if (e.type === "pointerup") onPan(next);
    else setDraft(next);
  }
  function stop(e) {
    if (drag.current?.id !== e.pointerId) return;
    if (e.type === "pointerup") move(e);
    drag.current = null;
    setDraft(null);
  }
  return (
    <button
      type="button"
      className={"clipPane" + (picking ? " picking" : movable ? " movable" : "")}
      onClick={select}
      onPointerDown={start}
      onPointerMove={move}
      onPointerUp={stop}
      onLostPointerCapture={stop}
      onPointerCancel={stop}
      disabled={disabled}
      aria-pressed={active}
      aria-label={"Edit " + (label || "Match camera")}
      title={movable ? "Drag to reposition" : label}
    >
      {centre && (
        <LiveCrop {...{ index, columns, rows, width, height, scale, centre }} source={original} />
      )}
      {label && (
        <span>
          {label}
          {zoom > 0 && " · +" + zoom + "%"}
        </span>
      )}
    </button>
  );
}

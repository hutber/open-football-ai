import { useEffect, useState, useMemo } from "react";
import ClipPane from "./ClipPane";
import ClipColour from "./ClipColour";
import { autoColour, hasColour } from "../../lib/clipColour.mjs";
import { requestClip } from "../../lib/clipRequest.mjs";
import { Icon } from "../Icons";
import { Dialog } from "../Shell";
import { stamp } from "../../lib/football";
import { cameraGrid, downloadAction, kinds } from "../../lib/reviewClips.mjs";
import { precise } from "../../lib/cuts";

function describe({ tracked, zoom, point, box, pan, colour }) {
  let note = tracked ? "" : "Track here to enable the player box. ";
  if (zoom && !pan)
    note += tracked
      ? "Zoom follows the tracked player. "
      : point
        ? "Zoom centres on the selected point. "
        : "Zoom centres on the frame. ";
  if (box) note += "The box only appears while tracking is available.";
  if (colour) note += "Colour changes apply only to this download.";
  else if (!zoom && !box) note += "Original video quality. The cut extends to nearby keyframes.";
  return note;
}

export default function Download({
  event,
  point,
  layout,
  t: playhead,
  data,
  player,
  scope,
  close,
}) {
  const cut = layout?.cut || event?.cut;
  const action = downloadAction(event, data.duration, data.goals);
  const showMatch = layout?.showMatch ?? true;
  const cameras = [
    ...(showMatch ? [{ match: true, label: "Match camera" }] : []),
    ...(layout?.views || []),
  ];
  const { columns, rows } = cameraGrid(cameras.length, 2);
  let t = event?.t ?? playhead;
  if (cut && (t < cut[0] || t >= cut[1] || t - cut[0] > 30 || cut[1] - t > 30))
    t = (cut[0] + cut[1]) / 2;
  t = Math.min(t, data.duration - 0.001);
  const limit =
    cut && (event?.touches || layout)
      ? Math.max(30, Number(((cut[1] - cut[0]) / 2).toFixed(6)))
      : 30;
  const [active, setActive] = useState(0);
  const [picking, setPicking] = useState(false);
  const [times, setTimes] = useState(() =>
    cameras.map(() => ({
      before: cut ? Number((t - cut[0]).toFixed(6)) : 4,
      after: cut ? Number((cut[1] - t).toFixed(6)) : 3,
    })),
  );
  const [settings, setSettings] = useState(() =>
    cameras.map((camera) => ({ zoom: 0, box: camera.match && layout ? null : false, point: null })),
  );
  const [preview, setPreview] = useState(null);
  const [original, setOriginal] = useState(null);
  const [error, setError] = useState("");
  const [writing, setWriting] = useState(false);
  const [loadingLut, setLoadingLut] = useState(false);
  const [compare, setCompare] = useState(null);
  // The moment the preview shows. The clip stays anchored on t.
  const [look, setLook] = useState(null);
  const camera = cameras[active];
  const { zoom, box, pan } = settings[active];
  const fullFrame = picking && zoom ? active : -1;
  function update(changes, index = active) {
    setCompare(null);
    setSettings((all) => all.map((s, i) => (i === index ? { ...s, ...changes } : s)));
  }
  // Colour can follow one camera or be shared by every camera in the clip.
  const [sharedColour, setSharedColour] = useState(false);
  const colourOf = ({ look, colour, lutName }) => ({ look, colour, lutName });
  function changeColour(changes) {
    if (!sharedColour) return update(changes);
    setCompare(null);
    setSettings((all) => all.map((s) => ({ ...s, ...changes })));
  }
  function shareColour(on) {
    setSharedColour(on);
    if (!on) return;
    setCompare(null);
    setSettings((all) => all.map((s) => ({ ...s, ...colourOf(all[active]) })));
  }
  // Each camera is measured on its own part of the first, unedited preview.
  async function autoColours() {
    const image = new Image();
    image.src = original;
    await image.decode();
    const canvas = document.createElement("canvas");
    canvas.width = 160;
    canvas.height = 90;
    const pen = canvas.getContext("2d", { willReadFrequently: true });
    const found = cameras.map((_, i) => {
      const [, , w = 1, h = 1] = preview?.framing?.[i] || [];
      const cellW = image.naturalWidth / columns;
      const cellH = image.naturalHeight / rows;
      pen.drawImage(
        image,
        ((i % columns) + (1 - w) / 2) * cellW,
        (Math.floor(i / columns) + (1 - h) / 2) * cellH,
        w * cellW,
        h * cellH,
        0,
        0,
        160,
        90,
      );
      return autoColour(pen.getImageData(0, 0, 160, 90).data);
    });
    setCompare(null);
    setSharedColour(false);
    setSettings((all) =>
      all.map((s, i) => ({ ...s, look: "Auto", colour: found[i], lutName: undefined })),
    );
  }
  function selectPane(e, index) {
    if (picking && active === index) {
      if (!ready) return;
      const rect = e.currentTarget.getBoundingClientRect();
      const x = (e.clientX - rect.left) / rect.width;
      const y = (e.clientY - rect.top) / rect.height;
      update({ point: e.detail ? [x, y] : [0.5, 0.5] });
    }
    setPicking(false);
    setCompare(null);
    setActive(index);
  }
  const frame = useMemo(
    () => ({
      key: data.key,
      id: player?.id ?? null,
      t,
      at: look ?? undefined,
      point: !event && point ? [point.x, point.y] : null,
      showMatch,
      box: showMatch ? settings[0].box : false,
      zoom: showMatch ? settings[0].zoom : 0,
      pan: showMatch ? settings[0].pan : undefined,
      colour:
        showMatch && compare !== 0 && hasColour(settings[0].colour)
          ? settings[0].colour
          : undefined,
      split: layout?.views.map(({ t, index, cut, extra }, i) => {
        const pos = i + Number(showMatch);
        const view = settings[pos];
        return {
          t,
          index,
          cut,
          extra,
          zoom: pos === fullFrame ? 0 : view.zoom,
          point: view.point,
          pan: view.pan,
          colour: compare !== pos && hasColour(view.colour) ? view.colour : undefined,
        };
      }),
    }),
    [data.key, player?.id, t, look, event, point, settings, layout, showMatch, fullFrame, compare],
  );
  const ready = preview?.frame === frame;
  // All panes share one match clock. A shorter pane holds its first and last frame.
  const ranges = times.map(({ before, after }) => [
    Math.max(0, t - before),
    Math.min(data.duration, t + Number(after)),
  ]);
  const start = Math.min(...ranges.map(([a]) => a));
  const end = Math.max(...ranges.map(([, b]) => b));
  const invalid = times.findIndex(
    ({ before, after }, i) =>
      [before, after].some((v) => v === "" || !(v >= 0 && v <= limit)) ||
      ranges[i][1] - ranges[i][0] < 0.09999,
  );
  const valid = invalid === -1;
  const shown = Math.min(Math.max(look ?? t, start), Math.max(start, end - 0.001));
  useEffect(() => {
    // Keep the previewed moment inside the clip when its length changes.
    if (valid && look !== null && look !== shown) setLook(shown);
  }, [valid, look, shown]);
  useEffect(() => {
    // Changing the duration leaves framing unchanged.
    const controller = new AbortController();
    setError("");
    async function load() {
      try {
        const { blob: image, headers } = await requestClip(
          scope + "/clip-preview",
          {
            ...frame,
            before: layout && cut ? t - cut[0] : 4,
            after: layout && cut ? cut[1] - t : 3,
          },
          { signal: controller.signal },
        );
        if (controller.signal.aborted) return;
        const framing = JSON.parse(headers.get("X-Clip-Framing") || "null");
        const url = URL.createObjectURL(image);
        // Keep the first, uncropped grid available throughout this download.
        setOriginal((first) => first || url);
        setPreview({
          frame,
          url,
          framing,
          settings,
          fullFrame,
          tracked: headers.get("X-Tracked") === "yes",
        });
      } catch (e) {
        if (!controller.signal.aborted) setError(e.message);
      }
    }
    // Wait briefly for a slider to settle before decoding a fresh camera grid.
    const settle = frame.at !== undefined || frame.colour || frame.split?.some((v) => v.colour);
    const timer = setTimeout(load, settle ? 150 : 0);
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [scope, frame, layout, cut, t, settings, fullFrame]);
  useEffect(
    () => () => {
      if (preview && preview.url !== original) URL.revokeObjectURL(preview.url);
    },
    [preview, original],
  );
  useEffect(
    () => () => {
      if (original) URL.revokeObjectURL(original);
    },
    [original],
  );
  const canSave = valid && ready && !writing && !loadingLut && !picking && compare === null;
  async function save(e) {
    e.preventDefault();
    if (!canSave) return;
    setWriting(
      layout || zoom || box || frame.colour
        ? "Rendering clip on this computer…"
        : "Copying the original video stream…",
    );
    setError("");
    try {
      const { blob, headers } = await requestClip(
        scope + "/clip",
        {
          ...frame,
          clipAction: e.currentTarget.elements.clipAction.value.trim() || action,
          touchTime: event?.t,
          passage: Boolean(event?.touches),
          before: t - start,
          after: end - t,
          matchRange: layout && showMatch ? ranges[0] : undefined,
          split: frame.split?.map((view, i) => {
            const pos = i + Number(showMatch);
            return times[pos].edited ? { ...view, range: ranges[pos] } : view;
          }),
        },
        { report: setWriting },
      );
      const link = document.createElement("a");
      link.download =
        headers.get("X-Clip-Filename") ||
        headers.get("Content-Disposition")?.match(/filename="([^"]+)"/)?.[1] ||
        "touchline.mp4";
      link.href = URL.createObjectURL(blob);
      document.body.append(link);
      link.click();
      link.remove();
      setTimeout(() => URL.revokeObjectURL(link.href), 60000);
      close();
    } catch (e) {
      setWriting(false);
      setError(e.message);
    }
  }
  let info = layout
    ? cameras.length > 1
      ? "One MP4 with match audio. Shorter views hold their first or last frame."
      : "This camera will be saved with match audio."
    : describe({ ...frame, tracked: preview?.tracked });
  if (pan) info = "This camera will keep the position you chose throughout the clip.";
  if (compare !== null)
    info = "Showing original colours. Select Show edits to return to your download.";
  if (picking)
    info = "Click the shirt of " + player.name + " in " + camera.label + " to track them here.";
  if (!ready) info = "Updating preview…";
  if (!valid)
    info =
      cameras[invalid].label +
      " needs 0–" +
      limit +
      " seconds on each side and at least 0.1 seconds total.";
  if (writing) info = writing;
  return (
    <Dialog id="clipDialog" aria-labelledby="clipTitle" onClose={close} locked={writing}>
      <form id="clipForm" onSubmit={save} aria-busy={!!writing}>
        <div className="line">
          <h2 id="clipTitle">
            Download clip{cameras.length > 1 && " · " + cameras.length + " cameras"}
          </h2>
          <button
            className="icon"
            type="button"
            id="clipClose"
            aria-label="Close"
            disabled={writing}
            onClick={close}
          >
            <Icon name="cross" />
          </button>
        </div>
        <div id="clipPoster" style={{ aspectRatio: (data.width * columns) / (data.height * rows) }}>
          {preview && (
            <img id="clipImage" alt="Clip framing preview" draggable={false} src={preview.url} />
          )}
          {(layout || zoom > 0) && (
            <div
              className={layout ? "clipPanes" : "clipPanes solo"}
              role="group"
              aria-label="Select a camera to edit"
              style={{
                gridTemplateColumns: "repeat(" + columns + ", minmax(0, 1fr))",
                gridTemplateRows: "repeat(" + rows + ", minmax(0, 1fr))",
              }}
            >
              {cameras.map(({ label, key }, i) => (
                <ClipPane
                  key={key || "match"}
                  index={i}
                  label={layout ? label : null}
                  active={i === active}
                  settings={settings[i]}
                  picking={picking && i === active}
                  ready={preview?.settings[i] === settings[i] && preview.fullFrame !== i}
                  original={original}
                  framing={preview?.framing?.[i]}
                  columns={columns}
                  rows={rows}
                  select={(e) => selectPane(e, i)}
                  onPan={(pan) => update({ pan }, i)}
                  disabled={writing || loadingLut}
                />
              ))}
            </div>
          )}
          {!layout && (
            <time id="clipTime">
              {cut
                ? "Cut · " + stamp(cut[0]) + " – " + stamp(cut[1])
                : (event ? "Touch · " : "Playhead · ") + stamp(t)}
            </time>
          )}
          {hasColour(settings[active].colour) && !picking && (
            <button
              type="button"
              id="clipCompare"
              aria-pressed={compare !== null}
              disabled={writing || loadingLut}
              onClick={() => setCompare(compare === null ? active : null)}
            >
              {compare === null ? "Show original" : "Show edits"}
            </button>
          )}
        </div>
        <label id="clipScrub">
          <span>Preview</span>
          <input
            type="range"
            aria-label="Moment shown in the preview"
            min={start}
            max={Math.max(start, end - 0.001)}
            step="0.04"
            value={shown}
            disabled={writing || picking || !valid}
            onChange={(e) => setLook(Number(e.target.value))}
          />
          <time>{precise(shown)}</time>
          {look !== null && look !== t && (
            <button type="button" className="flat" disabled={writing} onClick={() => setLook(null)}>
              Back to touch
            </button>
          )}
        </label>
        {layout && (
          <div className="clipEditing">
            <strong>Editing {camera.label}</strong>
            {valid && (
              <time>
                {stamp(ranges[active][0])} – {stamp(ranges[active][1])}
              </time>
            )}
            {cameras.length > 1 && <span>Click a view to edit it</span>}
          </div>
        )}
        <div className="clipLength">
          {["Before", "After"].map((label) => (
            <label key={label}>
              {label}{" "}
              <input
                type="number"
                id={"clip" + label}
                value={times[active][label.toLowerCase()]}
                onChange={(e) => {
                  const change = { [label.toLowerCase()]: e.target.value, edited: true };
                  setTimes((all) => all.map((v, i) => (i === active ? { ...v, ...change } : v)));
                }}
                min="0"
                max={limit}
                step="any"
                required
                disabled={writing}
              />{" "}
              s
            </label>
          ))}
          <strong id="clipDuration">
            {valid && (layout ? "MP4 " : "") + "≈ " + Number((end - start).toFixed(1)) + " s"}
          </strong>
        </div>
        <fieldset id="clipZoom" disabled={writing || picking || !preview}>
          <legend>
            Zoom
            {zoom > 0 && !picking && <small>Drag to reposition</small>}
            {pan && !picking && (
              <button
                type="button"
                className="flat"
                disabled={writing}
                onClick={() => update({ pan: undefined })}
              >
                Reset framing
              </button>
            )}
          </legend>
          <div>
            <input
              type="range"
              name="zoom"
              aria-label="Zoom"
              min="0"
              max="400"
              step="5"
              value={zoom}
              onChange={(e) => {
                const value = Number(e.target.value);
                update({ zoom: value, pan: value ? pan : undefined });
              }}
            />
            <output>{zoom ? "+" + zoom + "%" : "Full frame"}</output>
          </div>
        </fieldset>
        <ClipColour
          settings={settings[active]}
          change={changeColour}
          cameras={cameras.length}
          shared={sharedColour}
          setShared={shareColour}
          auto={original ? autoColours : null}
          disabled={writing || picking || !preview}
          loading={loadingLut}
          setLoading={setLoadingLut}
        />
        <div className="line">
          <label className="clipBoxLabel">
            <input
              type="checkbox"
              id="clipBox"
              disabled={writing || (camera.match && !preview?.tracked)}
              checked={
                camera.match ? (box ?? !!preview?.tracked) : picking || !!settings[active].point
              }
              onChange={(e) => {
                if (camera.match) update({ box: e.target.checked });
                else {
                  setPicking(e.target.checked);
                  if (settings[active].point) update({ point: null });
                }
              }}
            />{" "}
            Show player box and name
          </label>
          {settings[active].point && (
            <button
              className="flat"
              type="button"
              disabled={writing}
              onClick={() => {
                setPicking(true);
                update({ point: null });
              }}
            >
              Pick again
            </button>
          )}
        </div>
        <p id="clipInfo" role="status" className={!valid || error ? "error" : ""}>
          {error || info}
        </p>
        <div className="actions">
          <label className="clipAction" title="Describes this play in the filename only">
            Action
            <input
              name="clipAction"
              list="clipActions"
              defaultValue={action}
              placeholder={action}
              maxLength={32}
              disabled={!!writing}
              onFocus={(e) => e.target.select()}
            />
          </label>
          <datalist id="clipActions">
            {Object.values(kinds).map(([label]) => <option key={label} value={label} />)}
            <option value="Touch" />
            <option value="Save" />
            <option value="Header" />
          </datalist>
          <button id="clipCancel" type="button" disabled={writing} onClick={close}>
            Cancel
          </button>
          <button id="clipSave" type="submit" className="lime" disabled={!canSave}>
            <Icon name="download" />
            <span>{writing ? "Preparing…" : "Download MP4"}</span>
          </button>
        </div>
      </form>
    </Dialog>
  );
}

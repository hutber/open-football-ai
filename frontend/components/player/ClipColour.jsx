import { useRef, useState } from "react";
import { looks, readCube } from "../../lib/clipColour.mjs";

const controls = [
  ["Strength", 0, 100, 100],
  ["Brightness", -50, 50, 0],
  ["Contrast", -50, 50, 0],
  ["Saturation", -100, 100, 0],
  ["Warmth", -50, 50, 0],
  ["Sharpness", 0, 100, 0],
];

export default function ClipColour({
  settings,
  change,
  disabled,
  loading,
  setLoading,
  cameras = 1,
  shared,
  setShared,
  auto,
}) {
  const file = useRef(null);
  const [expanded, setExpanded] = useState(false);
  const [error, setError] = useState("");
  const { look = "Original", colour = {} } = settings;
  async function loadLut(e) {
    const item = e.target.files?.[0];
    e.target.value = "";
    if (!item) return;
    setError("");
    setLoading(true);
    try {
      if (!/\.cube$/i.test(item.name) || item.size > 16 * 1024 * 1024)
        throw Error("Choose a .cube file up to 16 MB.");
      const cube = readCube(await item.text());
      change({ look: "lut", lutName: item.name, colour: { cube } });
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  }
  function adjust(key, value) {
    setError("");
    const next = { ...colour, [key]: value };
    change({ colour: next, look: colour.cube ? "lut" : "Custom" });
  }
  return (
    <fieldset id="clipColour" aria-label="Colour adjustments" disabled={disabled || loading}>
      <div className="colourBar">
        <label htmlFor="clipLook">Colour</label>
        <select
          id="clipLook"
          value={look}
          onChange={(e) => {
            const name = e.target.value;
            setError("");
            change({ look: name, colour: looks[name], lutName: undefined });
          }}
        >
          {Object.keys(looks).map((name) => (
            <option key={name}>{name}</option>
          ))}
          {look === "Custom" && <option disabled>Custom</option>}
          {look === "Auto" && <option disabled>Auto</option>}
          {look === "lut" && <option value="lut">{settings.lutName}</option>}
        </select>
        <input
          ref={file}
          type="file"
          accept=".cube"
          aria-label="3D LUT file"
          hidden
          onChange={loadLut}
        />
        <button
          type="button"
          onClick={() => file.current.click()}
          title="Load a local 3D .cube file"
        >
          {loading ? "Loading…" : "Load LUT"}
        </button>
        <button
          type="button"
          disabled={!auto}
          title={
            cameras > 1
              ? "Work out the best colour for each camera from its own picture"
              : "Work out the best colour from this picture"
          }
          onClick={() => {
            setError("");
            auto().catch((err) => setError(err.message));
          }}
        >
          Auto LUT
        </button>
        <button
          type="button"
          aria-expanded={expanded}
          aria-controls="colourAdjustments"
          onClick={() => setExpanded(!expanded)}
        >
          Adjust
          <svg viewBox="0 0 16 16" aria-hidden="true">
            <path d="m4 6 4 4 4-4" />
          </svg>
        </button>
      </div>
      {cameras > 1 && (
        <label className="colourAll" title="Use this camera's colour on every camera in the clip">
          <input type="checkbox" checked={shared} onChange={(e) => setShared(e.target.checked)} />
          Apply to all cameras
        </label>
      )}
      <div id="colourAdjustments" hidden={!expanded}>
        {controls.map(([label, min, max, initial]) => {
          const key = label.toLowerCase();
          const value = colour[key] ?? initial;
          return (
            <label key={key}>
              {label}
              <input
                type="range"
                min={min}
                max={max}
                value={value}
                aria-label={label}
                onChange={(e) => adjust(key, Number(e.target.value))}
              />
              <output>
                {min < 0 && value > 0 && "+"}
                {value}
                {key === "strength" && "%"}
              </output>
            </label>
          );
        })}
      </div>
      {error && <p role="alert">{error}</p>}
    </fieldset>
  );
}

// The presets use the same controls as manual edits. Only the numbers and an
// optional packed colour table go to the local renderer.
export const looks = {
  Original: {},
  "Match day": { brightness: 4, contrast: 16, saturation: 18, warmth: 3, sharpness: 30 },
  Overcast: { brightness: 15, contrast: 12, saturation: 18, warmth: 14, sharpness: 20 },
  Floodlights: { brightness: 21, contrast: 8, saturation: -5, warmth: -15, sharpness: 12 },
};

export function hasColour(values) {
  return (
    !!values &&
    values.strength !== 0 &&
    Object.entries(values).some(([key, value]) => key !== "strength" && !!value)
  );
}

// Standard .cube files list RGB samples with the red index varying fastest.
// Pack the normalised values once, without passing a filename or path to the server.
export function readCube(text) {
  let table;
  let offset = 0;
  for (const raw of text.split(/\r?\n/)) {
    const line = raw.split("#", 1)[0].trim();
    if (!line) continue;
    const fields = line.split(/\s+/);
    const key = fields[0];
    if (key === "TITLE") continue;
    if (key === "LUT_3D_SIZE") {
      const size = Number(fields[1]);
      if (table || fields.length !== 2 || !Number.isInteger(size) || size < 2 || size > 65)
        throw Error("Choose a 3D LUT with a size from 2 to 65.");
      table = new Uint8ClampedArray(3 * size ** 3);
      continue;
    }
    if (key === "DOMAIN_MIN" || key === "DOMAIN_MAX" || key === "LUT_3D_INPUT_RANGE") {
      const expected = key === "DOMAIN_MIN" ? [0, 0, 0] : key === "DOMAIN_MAX" ? [1, 1, 1] : [0, 1];
      if (
        fields.length !== expected.length + 1 ||
        expected.some((v, i) => Number(fields[i + 1]) !== v)
      )
        throw Error("Choose a LUT with an input range from 0 to 1.");
      continue;
    }
    if (!table || fields.length !== 3 || offset >= table.length)
      throw Error("Choose a valid 3D .cube file.");
    for (const field of fields) {
      const value = Number(field);
      if (!Number.isFinite(value)) throw Error("Invalid colour in the LUT.");
      table[offset++] = value * 255;
    }
  }
  if (!table || offset !== table.length) throw Error("The 3D LUT is incomplete.");
  let bytes = "";
  for (let i = 0; i < table.length; i += 8192)
    bytes += String.fromCharCode(...table.subarray(i, i + 8192));
  return btoa(bytes);
}

// Choose slider values for one camera from a still of it (RGBA bytes, as a canvas gives them).
// It aims for a mid-grey median, a full tonal range, lively grass and neutral whites,
// and stays well inside the sliders so a dull day is lifted without looking processed.
export function autoColour(pixels) {
  // Two brightness counts: the whole picture, and the lower two thirds where the pitch is.
  const whole = new Uint32Array(256);
  const pitch = new Uint32Array(256);
  const from = Math.floor(pixels.length / 4 / 3) * 4;
  let count = 0, chroma = 0, neutral = 0, red = 0, blue = 0;
  for (let i = 0; i < pixels.length; i += 4) {
    const r = pixels[i], g = pixels[i + 1], b = pixels[i + 2];
    const y = Math.round(0.2126 * r + 0.7152 * g + 0.0722 * b);
    whole[y]++;
    if (i >= from) pitch[y]++;
    count++;
    const high = Math.max(r, g, b);
    const spread = high ? (high - Math.min(r, g, b)) / high : 0;
    // Very dark and very bright pixels say little about colour.
    if (y > 30 && y < 235) chroma += spread;
    if (spread < 0.12 && y > 60 && y < 235) {
      neutral++;
      red += r;
      blue += b;
    }
  }
  if (!count) return {};
  const level = (counts, share) => {
    const total = counts.reduce((a, b) => a + b, 0);
    let seen = 0;
    for (let y = 0; y < 256; y++) if ((seen += counts[y]) >= share * total) return y / 255;
    return 1;
  };
  const clamp = (value, low, high) => Math.round(Math.min(high, Math.max(low, value)));
  // The renderer's brightness is a gamma of 2 ** (-1.8 * brightness). Solve it for a mid-grey
  // median, halfway between the whole picture and the pitch so a bright sky does not leave
  // the players dark.
  const lift = (counts) => {
    const median = Math.min(0.95, Math.max(0.05, level(counts, 0.5)));
    return (-Math.log2(Math.log(0.46) / Math.log(median)) / 1.8) * 100;
  };
  const brightness = clamp(0.4 * (lift(whole) + lift(pitch)), -20, 25);
  const range = level(whole, 0.98) - level(whole, 0.02);
  const contrast = clamp((0.8 - range) * 90 + 6, 0, 30);
  const mean = chroma / count;
  const saturation = clamp((0.36 / Math.max(mean, 0.08) - 1) * 45, -10, 28);
  // Whites, greys and cloud should have as much red as blue.
  const warmth = neutral > count * 0.02 ? clamp(((blue - red) / (blue + red)) * 220, -15, 20) : 0;
  return { brightness, contrast, saturation, warmth, sharpness: 22 };
}

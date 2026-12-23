export const cutOf = (e, duration) => e.cut || [Math.max(0, e.t - 4), Math.min(duration, e.t + 3)];

// Touch review and the download dialog describe the same play. For a passage
// with several confirmed actions, use the most notable one in this order.
export const kinds = {
  goal: ["Goal", "goal"],
  assist: ["Assist", "assist"],
  shot: ["Shot", "shot"],
  tackle: ["Tackle", "tackle"],
  interception: ["Interception", "intercept"],
  recovery: ["Recovery", "refresh"],
  pass_complete: ["Completed pass", "pass"],
  pass_missed: ["Missed pass", "miss"],
};
export const kindOf = (e) =>
  e.verdict === "confirmed" && Object.hasOwn(kinds, e.action) ? e.action : undefined;

// A saved goal span is more precise than the goal time estimated from the match.
export const scoredIn = (clip, goals) =>
  (goals || []).some((g) =>
    g.span
      ? clip.touches.some((e) => e.t >= g.span[0] && e.t <= g.span[1])
      : !g.about && g.t >= clip.cut[0] && g.t <= clip.cut[1] + 10,
  );

export const clipKind = (clip, scored) =>
  scored ? "goal" : Object.keys(kinds).find((k) => clip.touches.some((e) => kindOf(e) === k));

export function downloadAction(event, duration, goals) {
  if (!event) return "Clip";
  const clip = event.touches ? event : { touches: [event], cut: cutOf(event, duration) };
  const kind = clipKind(clip, scoredIn(clip, goals));
  return kind ? kinds[kind][0] : "Touch";
}

export const MAX_VIEWS = 4;

// Playback can fit three across. Downloads cap each row at two, as in veo_clip.columns_for.
export function cameraGrid(views = 1, maxColumns = 3) {
  const columns = Math.min(maxColumns, views === 4 ? 2 : Math.max(1, views));
  return { columns, rows: Math.ceil(Math.max(1, views) / columns) };
}

// Which views a clip shows: the match camera, other cameras, or both. At least one is on.
export function shownCameras(camera) {
  const keys = camera?.keys || [];
  return { keys, match: !keys.length || camera.match !== false };
}

// A camera's key ends with the cut it was prepared for, so it changes when the cut is edited.
// Compare the part before it to keep a chosen camera switched on through a trim.
const cameraId = (key) => key.split("|").slice(0, -2).join("|");
export const hasCamera = (keys, key) => keys.some((k) => cameraId(k) === cameraId(key));
// The chosen cameras in the order they were switched on, which is the order of `keys`.
export const inChosenOrder = (keys, angles) =>
  keys.flatMap((k) => angles.find((a) => cameraId(a.key) === cameraId(k)) || []);

// Camera time at a match time, from the stretches the camera shares with the recording.
function cameraTime(spans, t) {
  const hits = spans.filter(([a, b]) => a <= t && t < b);
  if (hits.length !== 1) return null;
  const [a, b, c, d] = hits[0];
  return c + ((t - a) * (d - c)) / (b - a);
}

// Each camera preview covers one touch, even when the card spans several.
// Translate its first frame back to match time, including cameras that started late.
// With `cameras`, every other camera recording at the first touch follows the linked ones,
// marked `extra`, so a view the close-up check left out can still be switched on.
export function clipAngles(clip, duration, cameras) {
  if (!clip) return [];
  const linked = linkedAngles(clip, duration);
  if (!cameras?.length) return linked;
  const event = clip.touches?.[0] || clip;
  const [start, end] = cutOf(event, duration);
  const files = new Set(linked.map((a) => a.file));
  const extras = cameras.flatMap((camera) => {
    const local = files.has(camera.file) ? null : cameraTime(camera.spans, event.t);
    if (local == null) return [];
    const path = "/camera/" + event.t + "/" + camera.index;
    const cut = [Math.max(start, event.t - local), end];
    return {
      path,
      index: camera.index,
      extra: true,
      key: [path, camera.file, start, end].join("|"),
      t: event.t,
      file: camera.file,
      label: camera.label.replace(/\s+\d{2}\.\d{2}\.\d{4} \d{2}\.\d{2}$/, ""),
      cut,
    };
  });
  return [...linked, ...extras];
}

function linkedAngles(clip, duration) {
  return (clip.touches || [clip]).flatMap((event) => {
    const [start, end] = cutOf(event, duration);
    return (event.angles || []).map((angle, index) => {
      const path = "/angle/" + event.t + "/" + index;
      return {
        path,
        index,
        key: [path, angle.file, angle.t, start, end].join("|"),
        t: event.t,
        file: angle.file,
        label: angle.label.replace(/\s+\d{2}\.\d{2}\.\d{4} \d{2}\.\d{2}$/, ""),
        cut: [Math.max(start, event.t - angle.t), end],
      };
    });
  });
}

// Use the same chronological union as veo_reel.windows. Keep the observations
// intact so each touch retains its review, tracking reference and camera angles.
export function reviewClips(events, duration) {
  const cuts = events.map((event) => {
    const [start, end] = cutOf(event, duration);
    return { start, end, event };
  });
  cuts.sort((a, b) => a.start - b.start || a.event.t - b.event.t);
  const clips = [];
  for (const { start, end, event } of cuts) {
    const previous = clips.at(-1);
    if (previous && start <= previous.cut[1]) {
      previous.cut[1] = Math.max(previous.cut[1], end);
      previous.touches.push(event);
    } else {
      clips.push({ t: event.t, cut: [start, end], touches: [event] });
    }
  }
  return clips;
}

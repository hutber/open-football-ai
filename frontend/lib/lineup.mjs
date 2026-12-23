// Outfield lines from defence to attack. Matches FORMATIONS in veo_game.py.
export const FORMATIONS = [
  "4-4-2",
  "4-3-3",
  "4-2-3-1",
  "4-5-1",
  "4-1-4-1",
  "3-5-2",
  "3-4-3",
  "5-3-2",
  "5-4-1",
];

// A spot is [along, across] as fractions of the pitch: 0 is our goal line and the left touchline
// as the team attacks. The keeper comes first, then each line from the back.
export function slots(formation) {
  const lines = formation.split("-").map(Number);
  const spots = [[0.06, 0.5]];
  lines.forEach((count, line) => {
    const along = 0.24 + (line * 0.6) / Math.max(1, lines.length - 1);
    for (let i = 0; i < count; i++) spots.push([along, (i + 1) / (count + 1)]);
  });
  return spots;
}

const apart = (a, b) => Math.hypot(a[0] - b[0], (a[1] - b[1]) * 0.65);

// The nearest slot within reach of a dropped player, or the point itself.
export function snap(point, formation, reach = 0.07) {
  const [gap, slot] = slots(formation)
    .map((s) => [apart(s, point), s])
    .sort((a, b) => a[0] - b[0])[0];
  return gap <= reach ? slot : point;
}

// Move everyone on the pitch into the formation, closest pairs first, one player per slot.
export function arrange(spots, formation) {
  const free = slots(formation);
  const pairs = Object.entries(spots)
    .flatMap(([id, spot]) => free.map((slot) => [apart(spot, slot), id, slot]))
    .sort((a, b) => a[0] - b[0]);
  const placed = {};
  const taken = new Set();
  for (const [, id, slot] of pairs) {
    if (id in placed || taken.has(slot)) continue;
    placed[id] = slot;
    taken.add(slot);
  }
  return placed;
}

// Where a dragged player lands. Dropping on a team-mate swaps the two; null takes them off.
export function place(spots, id, point, formation) {
  const next = { ...spots };
  const from = next[id];
  delete next[id];
  if (!point) return next;
  const target = snap(point, formation);
  const other = Object.keys(next).find((o) => apart(next[o], target) < 0.045);
  if (other) {
    const there = next[other];
    if (from) next[other] = from;
    else delete next[other];
    next[id] = there;
  } else if (Object.keys(next).length < 11) next[id] = target;
  return next;
}

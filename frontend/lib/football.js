export const folderUrl = (p) => (p ? "/folder?" + new URLSearchParams({ path: p }) : "/");
export const gameUrl = (p) => "/game?" + new URLSearchParams({ path: p });
export const playerUrl = (path, id) => "/player?" + new URLSearchParams(id ? { path, id } : { path });
export const highlightsUrl = (id) => "/highlights?" + new URLSearchParams({ id });
export const gameApi = (key) => "/g/" + key + "/game";
export const human = (s) => s.replaceAll("_", " ");
export const gameName = (s) =>
  human(s.replace(/\.[^.]+$/, "").replace(/-/g, " "))
    .replace(/\b[a-z]/g, (c) => c.toUpperCase())
    .replace(/\bAfc\b/g, "AFC");
export const amount = (n, label) => n + " " + label + (n === 1 ? "" : "s");
export const stamp = (t) =>
  [Math.floor(t / 3600), Math.floor(t / 60) % 60, Math.floor(t) % 60]
    .map((x, i) => (i ? String(x).padStart(2, "0") : x))
    .join(":");
export const size = (n) =>
  n >= 1e9
    ? (n / 1e9).toFixed(1) + " GB"
    : n >= 1e6
      ? (n / 1e6).toFixed(1) + " MB"
      : Math.ceil(n / 1e3) + " KB";
export const eta = (n) =>
  n < 60
    ? "under a minute"
    : n < 3600
      ? "about " + Math.ceil(n / 60) + " min"
      : "about " + (n / 3600).toFixed(1) + " h";

export const queryFor = (path) => new URLSearchParams({ path }).toString();
export async function api(url, body, options = {}) {
  const response = await fetch(url, {
    ...options,
    ...(body
      ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }
      : {}),
  });
  if (!response.headers.get("content-type")?.includes("application/json"))
    throw Error("Touchline could not reach the local analysis service.");
  const result = await response.json();
  if (!response.ok) {
    const error = Error(result.error || "Unable to load this item.");
    error.status = response.status;
    throw error;
  }
  return result;
}

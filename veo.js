"use strict";
const $ = (id) => document.getElementById(id);
const video = $("movie"),
  canvas = $("overlay"),
  ctx = canvas.getContext("2d");
const icon = (id) => '<svg aria-hidden="true"><use href="#' + id + '"/></svg>';
let state,
  player,
  pending,
  page = 0,
  filter = "all",
  busy = false,
  editing = false,
  version = -1;
let segments = [],
  activeCard,
  inspecting,
  playUntil,
  loading = false,
  prevId;
const stamp = (t) =>
  [Math.floor(t / 3600), Math.floor(t / 60) % 60, Math.floor(t) % 60]
    .map((n, i) => (i ? String(n).padStart(2, "0") : n))
    .join(":");
function text(tag, value, cls) {
  const e = document.createElement(tag);
  e.textContent = value;
  if (cls) e.className = cls;
  return e;
}
function button(cls, title, action, symbol) {
  const b = text("button", "", cls);
  b.title = title;
  b.setAttribute("aria-label", title);
  if (symbol) b.innerHTML = icon(symbol);
  b.onclick = action;
  return b;
}
function picture(src, alt) {
  const img = new Image();
  img.src = src;
  img.alt = alt;
  img.loading = "lazy";
  return img;
}
function show(message, error = false) {
  $("message").textContent = message;
  $("message").classList.toggle("error", error);
}
function updateControls() {
  const current = player && !busy;
  $("downloadClip").disabled = !state.ready || !video.readyState;
  updateCutControls();
  for (const id of ["new", "players", "mark", "edit", "track", "reference", "scan", "export"])
    $(id).disabled = true;
  $("new").disabled = busy || !state.ready;
  $("players").disabled = busy || !state.players.length;
  $("mark").disabled = $("edit").disabled = !current;
  $("original").hidden = !player?.reference;
  if (player?.reference) $("original").textContent = "View reference · " + stamp(player.reference.t);
  $("track").disabled = $("reference").disabled = !current || !pending;
  $("feedback").classList.toggle("busy", busy);
  $("stop").hidden = !busy || !state.ready;
  const left = player?.matches.filter((a) => !checked(a)).length || 0;
  $("scanText").textContent = left
    ? "Scan " + left + " sightings"
    : player?.matches.length
      ? "All sightings checked"
      : "Scan for touches";
  $("scan").disabled = !current || !left;
  const count = player?.events.filter((e) => e.status === "keep").length || 0;
  $("count").textContent = count;
  $("export").disabled = !current || !count;
  $("hint").textContent = pending
    ? "Selected at " + stamp(pending.t) + ". Check the shirt before tracking this passage."
    : !player
      ? "Click a shirt in the video to name your first player."
      : player.reference
        ? "Click a shirt in the video or choose a similar shirt below to follow another passage."
        : "Click the player’s shirt. A clear back view helps find their number across the match.";
  for (const b of document.querySelectorAll("#review .line button")) b.disabled = busy;
}
function checked(a) {
  return player.checked.some((t) => Math.abs(t - a.t) <= 3);
}
function drawGrid() {
  const list = player?.matches || [],
    pages = Math.ceil(list.length / 8);
  if (page >= pages) page = 0;
  $("prev").disabled = page === 0;
  $("next").disabled = page + 1 >= pages;
  $("page").textContent = pages ? page + 1 + " / " + pages : "";
  $("total").textContent = list.length;
  const grid = $("grid");
  grid.replaceChildren();
  if (!list.length)
    grid.append(
      text("div", "Choose a clear shirt number as your reference to find other sightings.", "empty"),
    );
  for (const a of list.slice(8 * page, 8 * page + 8)) {
    const b = button("shot", "Check shirt at " + stamp(a.t), () => selectPoint(a));
    b.append(picture("/number/" + a.index, "Shirt number"), text("time", stamp(a.t)));
    b.classList.toggle("selected", pending === a);
    if (checked(a)) {
      const done = text("i", "");
      done.innerHTML = icon("tick");
      b.append(done);
      b.title += " · scanned";
    }
    grid.append(b);
  }
}
function drawReview() {
  const events = player?.events || [],
    list = $("review");
  $("marks").replaceChildren();
  for (const e of events) {
    if (e.status === "skip") continue;
    const marker = text("i", "", e.status);
    marker.style.left = (e.t / state.duration) * 100 + "%";
    $("marks").append(marker);
  }
  $("totalEvents").textContent = events.length;
  for (const f of $("filters").children) {
    f.classList.toggle("active", f.dataset.status === filter);
    f.onclick = () => {
      filter = f.dataset.status;
      drawReview();
    };
  }
  list.replaceChildren();
  for (const e of events.filter((e) => filter === "all" || filter === e.status)) {
    const card = text("article", "", "card " + e.status);
    card.dataset.t = e.t;
    const preview = button("preview", "Replay " + stamp(e.t), () => replay(e), "playIcon");
    preview.append(picture("/event/" + e.t, "Touch at " + stamp(e.t)), text("time", stamp(e.t)));
    preview.append(text("span", "", "cardLength"));
    labelCut(preview, e);
    holdButton(preview, () => {
      selectClip(e);
      openEditor();
    });
    const line = text("div", "", "line");
    const status = { review: "To review", keep: "Included", skip: "Skipped" }[e.status];
    line.append(text("span", status));
    if (e.seed) {
      const proof = button(
        "icon",
        "Check reference at " + stamp(e.seed.t),
        () => selectPoint(e.seed),
        "shirt",
      );
      line.append(proof);
    }
    for (const [status, cls, symbol, action] of [
      ["keep", "yes", "tick", "Include"],
      ["skip", "no", "cross", "Skip"],
    ]) {
      const btn = button(
        "icon " + cls,
        e.status === status ? "Return to review" : action,
        () => post("review", { t: e.t, status: e.status === status ? "review" : status }),
        symbol,
      );
      btn.disabled = busy;
      line.append(btn);
    }
    const download = button(
      "clipShortcut",
      "Download clip at " + stamp(e.t),
      () => openClip(e),
      "download",
    );
    card.append(preview, download, line);
    list.append(card);
  }
  if (!list.children.length)
    list.append(
      text(
        "div",
        !events.length
          ? "Track a player to find possible touches or use Mark touch to add this moment."
          : "No touches in this view.",
        "empty",
      ),
    );
  activeCard = null;
  highlightCard();
}
function highlightCard() {
  const card = [...$("review").children].find((c) =>
    inspecting
      ? Number(c.dataset.t) === inspecting.t
      : Math.abs(Number(c.dataset.t) - video.currentTime) < 0.8,
  );
  if (card !== activeCard) {
    activeCard?.classList.remove("current");
    card?.classList.add("current");
    activeCard = card;
  }
}
function setStatus(s) {
  busy = s.busy;
  show(s.error || s.message, Boolean(s.error));
  if (!s.ready) $("loading").textContent = s.error || s.message || "Preparing match…";
  updateControls();
}
async function refresh() {
  const s = await (await fetch("/state")).json();
  const first = !state;
  state = s;
  player = state.active;
  version = s.version;
  const changed = prevId !== player?.id;
  if (changed) {
    closeEditor();
    page = 0;
    filter = "all";
    pending = null;
    inspecting = null;
    playUntil = null;
  } else if (inspecting) {
    inspecting = player.events.find((e) => e.t === inspecting.t);
    if (!inspecting) closeEditor();
  }
  prevId = player?.id;
  if (first) {
    $("title").textContent = s.filename
      .replace(/\.mp4$/i, "")
      .replace(/[-_]/g, " ")
      .replace(/\b[a-z]/g, (c) => c.toUpperCase())
      .replace(/\bAfc\b/g, "AFC");
    $("source").textContent = s.filename + "  ·  " + s.width + " × " + s.height;
    $("duration").textContent = stamp(s.duration);
    $("seek").max = s.duration;
    canvas.width = s.width;
    canvas.height = s.height;
    $("screen").style.aspectRatio = s.width + "/" + s.height;
  }
  if (s.ready && !video.src) video.src = "/media";
  $("players").replaceChildren(
    ...s.players.map((p) => new Option(p.name, p.id, false, p.id === player?.id)),
  );
  if (!player) $("players").add(new Option("Choose a player", ""));
  $("saved").hidden = !player?.outputs.length;
  if (player?.outputs.length) {
    $("saved").href = "/reel/" + player.id + "/" + (player.outputs.length - 1) + ".mp4";
    $("saved").title = player.outputs.at(-1);
  }
  segments = (player?.runs || []).map((r) => r.rows).reverse();
  drawGrid();
  drawReview();
  setStatus(s);
  draw();
}
async function post(action, data = {}) {
  if (loading && action !== "stop") return;
  if (savesPending) await saveChain;
  loading = true;
  try {
    const response = await fetch("/" + action, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ key: state.key, id: player?.id ?? null, ...data }),
    });
    const s = await response.json();
    if (!response.ok) throw Error(s.error);
    if (action === "track") pending = null;
    if (action === "mark") filter = "all";
    await refresh();
    return true;
  } catch (e) {
    show(e.message, true);
    return false;
  } finally {
    loading = false;
  }
}
async function poll() {
  try {
    if (!loading && !savesPending && !drag) {
      const s = await (await fetch("/status")).json();
      if (savesPending || drag || loading) return;
      if (!state || version !== s.version || s.ready !== state.ready) await refresh();
      else if (busy || s.busy) setStatus(s);
    }
  } catch (e) {
    show("Local server disconnected. Reopen the match from Nemo.", true);
  } finally {
    setTimeout(poll, busy ? 800 : 3000);
  }
}
function jump(t) {
  video.pause();
  closeEditor();
  inspecting = null;
  playUntil = null;
  video.currentTime = Math.max(0, Math.min(t, state.duration - 0.05));
  pending = null;
  updateControls();
  document.querySelector("#grid .selected")?.classList.remove("selected");
  draw();
}
function selectPoint(a) {
  jump(a.t);
  pending = a;
  const index = player?.matches.indexOf(a) - 8 * page;
  if (index >= 0) $("grid").children[index]?.classList.add("selected");
  updateControls();
  draw();
  if (!player) openName(false);
}
function draw() {
  if (!state) return;
  const t = video.currentTime;
  ctx.clearRect(0, 0, canvas.width, canvas.height);
  if (pending && Math.abs(t - pending.t) < 0.15) {
    const { x, y } = pending;
    ctx.strokeStyle = "#15191c";
    ctx.lineWidth = 8;
    ctx.beginPath();
    ctx.arc(x, y, 31, 0, Math.PI * 2);
    ctx.stroke();
    ctx.strokeStyle = "#c1ff6f";
    ctx.lineWidth = 4;
    ctx.stroke();
    return;
  }
  for (const rows of segments) {
    if (!rows.length || t < rows[0].t - 0.1 || t > rows.at(-1).t + 0.1) continue;
    const r = rows.find((row) => Math.abs(row.t - t) < 0.09);
    if (!r) continue;
    const [x, y, w, h] = r.box,
      left = x - 8,
      top = y - 9;
    const accent = "#c0ff73";
    ctx.strokeStyle = accent;
    ctx.lineWidth = 4;
    ctx.shadowColor = "#0009";
    ctx.shadowBlur = 6;
    ctx.strokeRect(left, top, w + 16, h + 18);
    ctx.font = "bold 23px system-ui";
    const label = player.name.slice(0, 24);
    const length = ctx.measureText(label).width + 24;
    const bx = Math.max(0, Math.min(x + w / 2 - length / 2, state.width - length));
    const by = Math.max(0, top - 48);
    ctx.fillStyle = accent;
    ctx.beginPath();
    ctx.roundRect(bx, by, length, 37, 7);
    ctx.fill();
    ctx.shadowBlur = 0;
    ctx.fillStyle = "#131a0e";
    ctx.fillText(label, bx + 12, by + 27);
    if (r.ball) {
      ctx.strokeStyle = "#fff";
      ctx.lineWidth = 2.8;
      ctx.beginPath();
      ctx.arc(r.ball[0], r.ball[1], r.ball[2] * 0.75 + 5, 0, Math.PI * 2);
      ctx.stroke();
    }
    return;
  }
}
function toggle() {
  if (video.paused) {
    if (inspecting) {
      const [start, end] = cutOf(inspecting);
      if (video.currentTime < start || video.currentTime >= end - 0.06) video.currentTime = start;
      playUntil = end;
    } else playUntil = null;
    video.play();
  } else video.pause();
}
function openName(edit) {
  video.pause();
  editing = edit;
  $("dialogTitle").textContent = edit ? "Rename player" : "New player";
  $("name").value = edit ? player.name : "";
  $("naming").showModal();
  $("name").focus();
}
$("playerForm").onsubmit = async (e) => {
  e.preventDefault();
  const point = pending;
  const name = $("name").value.trim();
  if (!name) return;
  $("naming").close();
  if ((await post(editing ? "rename" : "new", { name })) && !editing && point) selectPoint(point);
};
$("new").onclick = () => openName(false);
$("edit").onclick = () => openName(true);
$("cancel").onclick = () => $("naming").close();
$("help").onclick = () => {
  video.pause();
  $("guide").showModal();
};
$("dismiss").onclick = () => $("guide").close();
$("players").onchange = (e) => post("select", { player: e.target.value });
$("prev").onclick = () => {
  page--;
  drawGrid();
};
$("next").onclick = () => {
  page++;
  drawGrid();
};
$("track").onclick = () => post("track", pending);
$("original").onclick = () => selectPoint(player.reference);
$("reference").onclick = () => post("track", { ...pending, reference: true });
for (const id of ["export", "stop", "scan"]) $(id).onclick = () => post(id);
$("mark").onclick = () => {
  video.pause();
  post("mark", { t: video.currentTime });
};
canvas.onclick = (e) => {
  const b = canvas.getBoundingClientRect();
  selectPoint({
    t: video.currentTime,
    x: Math.floor(((e.clientX - b.left) * canvas.width) / b.width),
    y: Math.floor(((e.clientY - b.top) * canvas.height) / b.height),
  });
};
video.onloadedmetadata = () => {
  const focus =
    player?.events.find((e) => e.status === "keep" && e.seed && Math.abs(e.seed.t - e.t) < 0.2) ||
    player?.events.find((e) => e.status === "keep") ||
    player?.reference;
  jump(focus?.t ?? 0);
};
video.onloadeddata = () => {
  $("loading").hidden = true;
  updateControls();
  draw();
};
video.onerror = () => {
  $("loading").hidden = false;
  $("loading").textContent = "Playback failed. Open this page in a browser with H.264 support.";
};
video.ontimeupdate = () => {
  checkEnd();
  updateCutPlayhead();
  $("seek").value = video.currentTime;
  $("seek").style.setProperty("--at", (video.currentTime / state.duration) * 100 + "%");
  if (document.activeElement !== $("time")) $("time").value = stamp(video.currentTime);
  highlightCard();
  draw();
};
function drawPlaying() {
  checkEnd();
  updateCutPlayhead();
  draw();
  if (!video.paused) requestAnimationFrame(drawPlaying);
}
video.onplay = () => {
  pending = null;
  document.querySelector("#grid .selected")?.classList.remove("selected");
  updateControls();
  $("play").innerHTML = icon("pauseIcon");
  drawPlaying();
};
video.onpause = () => {
  $("play").innerHTML = icon("playIcon");
  draw();
};
video.onseeked = draw;
$("play").innerHTML = icon("playIcon");
$("play").onclick = toggle;
$("back").onclick = () => extend(-5);
$("forward").onclick = () => extend(5);
$("seek").oninput = (e) => jump(Number(e.target.value));
$("speed").onchange = (e) => (video.playbackRate = Number(e.target.value));
$("volume").innerHTML = icon("sound");
$("volume").onclick = () => {
  video.muted = !video.muted;
  $("volume").innerHTML = icon(video.muted ? "silent" : "sound");
};
$("full").onclick = () =>
  document.fullscreenElement ? document.exitFullscreen() : $("player").requestFullscreen();
$("time").onfocus = (e) => e.target.select();
$("time").onchange = (e) => {
  const value = e.target.value.trim();
  if (/^\d+(:\d{1,2}){0,2}(\.\d+)?$/.test(value))
    jump(value.split(":").reduce((a, b) => a * 60 + Number(b), 0));
  e.target.value = stamp(video.currentTime);
};
$("time").onkeydown = (e) => {
  if (e.key === "Enter") e.target.blur();
};
document.onkeydown = (e) => {
  if (
    !state?.ready ||
    document.querySelector("dialog[open]") ||
    e.target.matches("input,select,button,a")
  )
    return;
  if (e.code === "Space") {
    e.preventDefault();
    toggle();
  }
  if (e.key === "ArrowLeft" || e.key === "ArrowRight") {
    e.preventDefault();
    const t = video.currentTime + (e.key === "ArrowLeft" ? -1 : 1) / state.fps;
    if (inspecting) seekClip(t);
    else jump(t);
  }
};
poll();

// A card keeps its own time even when playback has reached the end of the replay.
const clipDialog = $("clipDialog"),
  clipForm = $("clipForm");
let clipTarget,
  posterUrl,
  posterRequest,
  clipTracked = false,
  writing = false;
function openClip(event) {
  video.pause();
  clipTarget = {
    key: state.key,
    id: player?.id ?? null,
    t: event?.t ?? video.currentTime,
    point: !event && pending ? [pending.x, pending.y] : null,
  };
  clipForm.reset();
  if (event?.cut) {
    const [start, end] = event.cut;
    if (event.t < start || event.t >= end) clipTarget.t = (start + end) / 2;
    $("clipBefore").value = Number((clipTarget.t - start).toFixed(6));
    $("clipAfter").value = Number((end - clipTarget.t).toFixed(6));
  }
  clipTarget.t = Math.min(clipTarget.t, state.duration - 0.001);
  $("clipBox").disabled = true;
  $("clipTime").textContent = event?.cut
    ? "Cut · " + stamp(event.cut[0]) + " – " + stamp(event.cut[1])
    : (event ? "Touch · " : "Playhead · ") + stamp(clipTarget.t);
  $("clipPoster").style.aspectRatio = state.width + "/" + state.height;
  $("clipImage").hidden = true;
  $("clipSave").disabled = true;
  clipDialog.showModal();
  previewClip();
}
function settings() {
  return {
    ...clipTarget,
    before: $("clipBefore").valueAsNumber,
    after: $("clipAfter").valueAsNumber,
    zoom: Number(clipForm.elements.zoom.value),
    box: $("clipBox").checked,
  };
}
function describeClip() {
  const { before, after, t, zoom, box, point } = settings();
  const duration = Math.min(after, state.duration - t) + Math.min(before, t);
  const valid = clipForm.checkValidity() && duration >= 0.09999;
  $("clipDuration").textContent = valid ? "≈ " + Number(duration.toFixed(1)) + " s" : "";
  $("clipSave").disabled = !valid || !!posterRequest || writing || $("clipImage").hidden;
  let note = "";
  if (!clipTracked) note = "Track here to enable the player box. ";
  if (zoom)
    note += clipTracked
      ? "Zoom follows the tracked player. "
      : point
        ? "Zoom centres on the selected point. "
        : "Zoom centres on the frame. ";
  if (box) note += "The box only appears while tracking is available.";
  if (!zoom && !box) note += "Original video quality. The cut extends to nearby keyframes.";
  $("clipInfo").classList.toggle("error", !valid);
  $("clipInfo").textContent = valid
    ? note
    : "Choose 0–30 seconds on each side and include at least 0.1 seconds.";
  return valid;
}
async function clipRequest(path, body, signal) {
  const response = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
    signal,
  });
  if (!response.ok) {
    const info = await response.json().catch(() => ({}));
    throw Error(info.error || "Could not prepare this clip. Please try again.");
  }
  return response;
}
function clipError(e) {
  $("clipInfo").classList.add("error");
  $("clipInfo").textContent = e.message;
}
async function previewClip() {
  posterRequest?.abort();
  const controller = new AbortController();
  posterRequest = controller;
  $("clipSave").disabled = true;
  $("clipInfo").classList.remove("error");
  $("clipInfo").textContent = "Updating preview…";
  try {
    // Framing is independent of the lead-in and tail.
    const response = await clipRequest(
      "/clip-preview",
      { ...settings(), before: 4, after: 3 },
      controller.signal,
    );
    const image = await response.blob();
    if (controller.signal.aborted) return;
    clipTracked = response.headers.get("X-Tracked") === "yes";
    $("clipBox").disabled = !clipTracked;
    if (posterUrl) URL.revokeObjectURL(posterUrl);
    posterUrl = URL.createObjectURL(image);
    $("clipImage").src = posterUrl;
    $("clipImage").hidden = false;
    posterRequest = null;
    describeClip();
  } catch (e) {
    if (controller.signal.aborted) return;
    posterRequest = null;
    $("clipImage").hidden = true;
    clipError(e);
  }
}
$("downloadClip").onclick = () => openClip(inspecting);
$("clipClose").onclick = $("clipCancel").onclick = () => clipDialog.close();
$("clipBefore").oninput = $("clipAfter").oninput = describeClip;
$("clipZoom").onchange = $("clipBox").onchange = previewClip;
clipDialog.oncancel = (e) => {
  if (writing) e.preventDefault();
};
clipDialog.onclose = () => {
  posterRequest?.abort();
  posterRequest = null;
  if (posterUrl) URL.revokeObjectURL(posterUrl);
  posterUrl = null;
};
clipForm.onsubmit = async (e) => {
  e.preventDefault();
  if (writing || posterRequest || $("clipImage").hidden || !describeClip()) return;
  const body = settings();
  writing = true;
  clipForm.setAttribute("aria-busy", "true");
  const controls = [...clipForm.querySelectorAll("button,input")].filter((el) => !el.disabled);
  controls.forEach((el) => (el.disabled = true));
  $("clipSave").querySelector("span").textContent = "Preparing…";
  $("clipInfo").textContent =
    body.zoom || body.box ? "Rendering clip on this computer…" : "Copying the original video stream…";
  try {
    const response = await clipRequest("/clip", body);
    const blob = await response.blob();
    const link = document.createElement("a");
    link.download =
      response.headers.get("Content-Disposition")?.match(/filename="([^"]+)"/)?.[1] || "touchline.mp4";
    link.href = URL.createObjectURL(blob);
    document.body.append(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(link.href), 60000);
    clipDialog.close();
    show("Clip sent to your browser’s downloads.");
  } catch (e) {
    clipError(e);
  } finally {
    writing = false;
    clipForm.removeAttribute("aria-busy");
    controls.forEach((el) => (el.disabled = false));
    $("clipSave").querySelector("span").textContent = "Download MP4";
  }
};

// Cut positions belong to the review event. The original timestamp remains its stable ID.
let drag = null,
  radius = 12,
  strip,
  savesPending = 0,
  saveChain = Promise.resolve();
const clamp = (n, a, b) => Math.max(a, Math.min(n, b));
const precise = (t) => stamp(t) + "." + String(Math.floor((t % 1) * 100)).padStart(2, "0");
const lengthText = ([a, b]) => Number((b - a).toFixed(2)) + " s";
const cutOf = (e) => e.cut || [Math.max(0, e.t - 4), Math.min(state.duration, e.t + 3)];
const limits = (e, r = 30) => [Math.max(0, e.t - r), Math.min(state.duration, e.t + r)];
const spanFor = (e) =>
  [12, 20, 30].find((r) => {
    const [a, b] = cutOf(e);
    return a >= e.t - r + 2 && b <= e.t + r - 2;
  }) || 30;
function labelCut(preview, e) {
  const cut = cutOf(e);
  preview.querySelector(".cardLength").textContent = lengthText(cut);
  preview.classList.toggle("edited", !!e.cut);
  preview.title = "Play " + precise(cut[0]) + " – " + precise(cut[1]) + " · Hold to edit";
}
function checkEnd() {
  if (playUntil != null && video.currentTime >= playUntil) {
    const end = playUntil;
    playUntil = null;
    video.pause();
    if (Math.abs(video.currentTime - end) > 0.01) video.currentTime = end;
  }
}
function seekClip(t) {
  video.pause();
  playUntil = null;
  video.currentTime = clamp(t, 0, state.duration - 0.001);
  updateCutPlayhead();
  draw();
}
function selectClip(e) {
  closeEditor();
  pending = null;
  inspecting = e;
  radius = spanFor(e);
  seekClip(cutOf(e)[0]);
  updateControls();
  highlightCard();
  loadStrip();
}
function replay(e) {
  selectClip(e);
  revealPlayer();
  playUntil = cutOf(e)[1];
  video.play();
}
function revealPlayer() {
  const playerView = $("player");
  if (!document.fullscreenElement)
    playerView.scrollIntoView({ block: playerView.clientHeight > innerHeight ? "end" : "nearest" });
}
function updateCutControls() {
  const selected = !!inspecting;
  $("player").classList.toggle("inspecting", selected);
  $("back").title = selected ? "Start the selected clip 5 seconds earlier" : "Back five seconds";
  $("forward").title = selected ? "End the selected clip 5 seconds later" : "Forward five seconds";
  $("back").setAttribute("aria-label", $("back").title);
  $("forward").setAttribute("aria-label", $("forward").title);
  $("editCut").hidden = !selected || !$("cutEditor").hidden;
  $("timeline").title = selected ? "Hold to edit this clip · Click to seek the match" : "Seek the match";
  $("back").disabled = $("forward").disabled = false;
  if (!selected) return;
  const cut = cutOf(inspecting),
    [a, b] = limits(inspecting);
  $("editCut").querySelector("span").textContent = "Edit cut · " + lengthText(cut);
  $("back").disabled = busy || cut[0] <= a + 0.00001;
  $("forward").disabled = busy || cut[1] >= b - 0.00001;
  $("cutReset").disabled = busy || !inspecting.cut;
  if (!$("cutEditor").hidden && !drag) drawCut(cut);
}
function commitCut(next) {
  const event = inspecting;
  if (!event || busy) return;
  if (next) event.cut = next;
  else delete event.cut;
  const cut = cutOf(event);
  const preview = activeCard?.querySelector(".preview");
  if (preview) labelCut(preview, event);
  if (radius < spanFor(event)) {
    radius = spanFor(event);
    loadStrip();
  }
  updateCutControls();
  const payload = { key: state.key, id: player.id, t: event.t, cut: next };
  savesPending++;
  $("cutStatus").textContent = "Saving…";
  saveChain = saveChain.then(async () => {
    try {
      const res = await fetch("/trim", {
        method: "POST",
        keepalive: true,
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      const result = await res.json();
      if (!res.ok) throw Error(result.error);
      if (result.version === version + 1) version = result.version;
      if (savesPending === 1) $("cutStatus").textContent = "Saved";
    } catch (e) {
      $("cutStatus").textContent = "Save failed";
      if (savesPending === 1) await refresh().catch(() => {});
      show(e.message, true);
    } finally {
      savesPending--;
    }
  });
}
function extend(seconds) {
  if (!inspecting) return jump(video.currentTime + seconds);
  if (busy) return;
  const [lo, hi] = limits(inspecting);
  const [a, b] = cutOf(inspecting);
  const next = seconds < 0 ? [Math.max(lo, a + seconds), b] : [a, Math.min(hi, b + seconds)];
  commitCut(next);
  seekClip(seconds < 0 ? next[0] : Math.max(next[0], next[1] - 1 / state.fps));
}
function loadStrip() {
  if (!inspecting) return;
  const url = "/filmstrip/" + player.id + "/" + inspecting.t + "/" + radius;
  if (strip?.getAttribute("src") === url && strip.naturalWidth) return;
  $("stripLoading").hidden = false;
  $("stripLoading").textContent = "Loading frames…";
  $("cutFrames").getContext("2d").clearRect(0, 0, $("cutFrames").width, $("cutFrames").height);
  const img = new Image();
  strip = img;
  img.onload = () => {
    if (strip === img) paintStrip();
  };
  img.onerror = () => {
    if (strip === img) $("stripLoading").textContent = "Frames unavailable";
  };
  img.src = url;
}
function paintStrip() {
  if (!$("film").clientWidth || !strip?.naturalWidth) return;
  const canvas = $("cutFrames"),
    cx = canvas.getContext("2d");
  const w = (canvas.width = $("film").clientWidth * 2),
    h = (canvas.height = $("film").clientHeight * 2);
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
  $("stripLoading").hidden = true;
}
new ResizeObserver(paintStrip).observe($("film"));
function openEditor() {
  if (!inspecting) return;
  video.pause();
  $("cutEditor").hidden = false;
  $("timeline").hidden = true;
  $("cutAt").textContent = stamp(inspecting.t);
  $("cutStatus").textContent = savesPending ? "Saving…" : inspecting.cut ? "Saved" : "";
  updateCutControls();
  if (!strip || (strip.complete && !strip.naturalWidth)) loadStrip();
  paintStrip();
  revealPlayer();
}
function closeEditor() {
  drag = null;
  $("cutEditor").hidden = true;
  $("timeline").hidden = false;
  $("editCut").hidden = !inspecting;
}
function position(t) {
  const [a, b] = limits(inspecting, radius);
  return clamp(((t - a) / (b - a)) * 100, 0, 100) + "%";
}
function updateCutPlayhead() {
  if (!inspecting || $("cutEditor").hidden) return;
  $("cutPlayhead").style.left = position(video.currentTime);
}
function drawCut(cut) {
  const [a, b] = cut,
    [lo, hi] = limits(inspecting, radius);
  $("cutLength").textContent = lengthText(cut);
  $("cutStart").textContent = precise(a);
  $("cutEnd").textContent = precise(b);
  $("cutScale").textContent = lengthText([lo, hi]) + " view";
  $("cutScale").disabled = radius === 30 && spanFor({ ...inspecting, cut }) === 30;
  $("film").style.setProperty("--left", position(a));
  $("film").style.setProperty("--right", position(b));
  $("cutTouch").style.left = position(inspecting.t);
  for (const [id, t, min, max] of [
    ["cutIn", a, lo, b - 0.1],
    ["cutOut", b, a + 0.1, hi],
    ["cutWindow", a, lo, hi - (b - a)],
  ]) {
    const el = $(id);
    el.setAttribute("aria-valuemin", min);
    el.setAttribute("aria-valuemax", max);
    el.setAttribute("aria-valuenow", t);
    el.setAttribute("aria-valuetext", precise(t));
  }
  updateCutPlayhead();
}
function moved(cut, part, step) {
  const [a, b] = cut,
    [lo, hi] = limits(inspecting, radius);
  if (part === "in") return [clamp(a + step, lo, b - 0.1), b];
  if (part === "out") return [a, clamp(b + step, a + 0.1, hi)];
  const offset = clamp(step, lo - a, hi - b);
  return [Math.max(lo, a + offset), Math.min(hi, b + offset)];
}
function viewEdge(next, part) {
  seekClip(part === "out" ? Math.max(next[0], next[1] - 1 / state.fps) : next[0]);
  drawCut(next);
}
$("film").onpointerdown = (e) => {
  if (!inspecting || !e.isPrimary || e.button !== 0 || busy) return;
  e.preventDefault();
  video.pause();
  const rect = $("film").getBoundingClientRect(),
    [lo, hi] = limits(inspecting, radius);
  const secondsPerPixel = (hi - lo) / rect.width;
  const part = e.target.closest("[data-part]")?.dataset.part;
  drag = { part, id: e.pointerId, cut: cutOf(inspecting), x: e.clientX, rect, lo, secondsPerPixel };
  $("film").setPointerCapture(e.pointerId);
};
$("film").onpointermove = (e) => {
  if (!drag || drag.id !== e.pointerId) return;
  const dx = e.clientX - drag.x;
  if (!drag.part) {
    seekClip(drag.lo + clamp(e.clientX - drag.rect.left, 0, drag.rect.width) * drag.secondsPerPixel);
    return;
  }
  if (!drag.next && Math.abs(dx) < 2) return;
  const frames = Math.round(dx * drag.secondsPerPixel * state.fps);
  drag.next = moved(drag.cut, drag.part, frames / state.fps);
  viewEdge(drag.next, drag.part);
};
$("film").onpointerup = (e) => {
  if (!drag || drag.id !== e.pointerId) return;
  const d = drag;
  drag = null;
  if (d.next) commitCut(d.next);
  else if (d.part === "in" || d.part === "out") viewEdge(d.cut, d.part);
  else seekClip(d.lo + clamp(e.clientX - d.rect.left, 0, d.rect.width) * d.secondsPerPixel);
};
$("film").onlostpointercapture = () => {
  if (drag) {
    drag = null;
    updateCutControls();
  }
};
$("film").onkeydown = (e) => {
  const part = e.target.dataset.part;
  if (!part || busy || !["ArrowLeft", "ArrowRight"].includes(e.key)) return;
  e.preventDefault();
  e.stopPropagation();
  const delta = (e.key === "ArrowLeft" ? -1 : 1) * (e.shiftKey ? 1 : 1 / state.fps);
  const next = moved(cutOf(inspecting), part, delta);
  viewEdge(next, part);
  commitCut(next);
};
$("editCut").onclick = openEditor;
$("cutDone").onclick = closeEditor;
$("cutReset").onclick = () => {
  commitCut(null);
  radius = 12;
  loadStrip();
  viewEdge(cutOf(inspecting), "in");
};
$("cutScale").onclick = () => {
  radius = radius === 30 ? spanFor(inspecting) : 30;
  loadStrip();
  drawCut(cutOf(inspecting));
};

// Delay seeking on a selected replay until we can distinguish a press from a hold.
function holdButton(el, action) {
  let timer,
    held = false;
  el.addEventListener("pointerdown", (e) => {
    if (e.button !== 0 || !e.isPrimary) return;
    held = false;
    clearTimeout(timer);
    timer = setTimeout(() => {
      held = action() !== false;
    }, 500);
  });
  for (const type of ["pointerleave", "pointerup", "pointercancel"])
    el.addEventListener(type, () => clearTimeout(timer));
  el.addEventListener(
    "click",
    (e) => {
      if (held && e.detail !== 0) {
        e.preventDefault();
        e.stopImmediatePropagation();
      }
      held = false;
    },
    true,
  );
  el.addEventListener("contextmenu", (e) => {
    if (held) e.preventDefault();
  });
}
holdButton($("play"), () => (inspecting ? openEditor() : false));
const timeline = $("timeline");
let press;
function timelineTime(x) {
  const r = $("seek").getBoundingClientRect();
  return clamp((x - r.left - 6) / (r.width - 12), 0, 1) * state.duration;
}
timeline.addEventListener(
  "pointerdown",
  (e) => {
    if (!inspecting || e.button !== 0 || !e.isPrimary) return;
    e.preventDefault();
    timeline.setPointerCapture(e.pointerId);
    const timer = setTimeout(() => {
      if (!press) return;
      press.held = true;
      openEditor();
    }, 500);
    press = { id: e.pointerId, x: e.clientX, timer };
  },
  true,
);
timeline.onpointermove = (e) => {
  if (!press || press.id !== e.pointerId || press.held) return;
  if (press.scrub || Math.abs(e.clientX - press.x) > 6) {
    clearTimeout(press.timer);
    press.scrub = true;
    jump(timelineTime(e.clientX));
  }
};
timeline.onpointerup = (e) => {
  if (!press || press.id !== e.pointerId) return;
  clearTimeout(press.timer);
  if (!press.held) jump(timelineTime(e.clientX));
  press = null;
};
timeline.onlostpointercapture = timeline.onpointercancel = () => {
  if (press) clearTimeout(press.timer);
  press = null;
};
timeline.oncontextmenu = (e) => {
  if (inspecting) e.preventDefault();
};

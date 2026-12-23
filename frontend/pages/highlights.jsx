import { useEffect, useRef, useState } from "react";
import Head from "next/head";
import { useRouter } from "next/router";
import { amount, api, human } from "../lib/football";
import { clamp, lengthText, precise } from "../lib/cuts";
import { EditorTitle, Header, LibraryShell, Photo } from "../components/Shell";
import { Icon } from "../components/Icons";
import VideoScreen from "../components/VideoScreen";
import Cut from "../components/highlights/Cut";

const FPS = 30;
const endpoint = "/api/highlights";

export default function HighlightsPage() {
  const { isReady, query } = useRouter();
  const id = String(query.id || "");
  return isReady ? <Editor key={id} id={id} /> : null;
}

// "Goal 02 - Recording 0-41-07" or "Goal 02 - 1H 12m34s" as shown on the video.
function clockOf(name) {
  const detail = name.replace(/^(?:Goal|Play) \d+(?: - )?/, "");
  const recording = detail.match(/^Recording (\d+)-(\d\d)-(\d\d)/);
  return recording ? recording.slice(1).join(":") : detail;
}

// Number the kept highlights as the renderer will, in playing order.
function titles(segments) {
  const count = { goal: 0, play: 0 };
  return segments.map((s) =>
    s.enabled
      ? (s.kind === "goal" ? "Goal " : "Play ") + String(++count[s.kind]).padStart(2, "0")
      : "",
  );
}

const usedViews = (segment) => segment.views.filter((v) => v.used);
const lengthOf = (segment) => usedViews(segment).reduce((n, v) => n + v.window[1] - v.window[0], 0);
const seconds = (n) =>
  n < 60 ? n.toFixed(1) + " s" : Math.floor(n / 60) + " min " + Math.round(n % 60) + " s";

function Editor({ id }) {
  const [data, setData] = useState(null);
  const [error, setError] = useState("");
  const [at, setAt] = useState({ segment: 0, view: 0 });
  const [time, setTime] = useState(0);
  const [playing, setPlaying] = useState(false);
  const [muted, setMuted] = useState(false);
  const [loaded, setLoaded] = useState(false);
  const [failed, setFailed] = useState(false);
  const [saving, setSaving] = useState("");
  const [rendered, setRendered] = useState(0);
  const video = useRef(null);
  const screen = useRef(null);
  const queue = useRef(Promise.resolve());
  const token = useRef(0);
  // After a view loads: start playing, and continue through the rest of the edit.
  const next = useRef({ play: false, chain: false });
  const following = useRef(null);

  useEffect(() => {
    const controller = new AbortController();
    api(endpoint + "?" + new URLSearchParams({ id }), null, { signal: controller.signal }).then(
      (plan) => {
        setData(plan);
        const first = plan.segments.findIndex((s) => s.enabled);
        if (first > 0) setAt({ segment: first, view: 0 });
      },
      (e) => {
        if (!controller.signal.aborted) setError(e.message);
      },
    );
    return () => controller.abort();
  }, [id]);

  const running = !!data?.job?.running;
  useEffect(() => {
    if (!running) return;
    const controller = new AbortController();
    let timer;
    async function poll() {
      try {
        const plan = await api(endpoint + "?" + new URLSearchParams({ id }), null, {
          signal: controller.signal,
        });
        setData(plan);
        if (plan.job?.running) timer = setTimeout(poll, 1000);
        else setRendered(Date.now());
      } catch (e) {
        if (!controller.signal.aborted) setError(e.message);
      }
    }
    timer = setTimeout(poll, 800);
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [running, id]);

  const segment = data?.segments[at.segment];
  const view = segment?.views[at.view];
  const lo = view?.range[0] || 0;
  const end = view?.window[1];
  const src = view && `${endpoint}/${id}/${at.segment}/${at.view}/`;

  // Apply the edit at once and save rapid changes in order. The server's answer wins.
  function send(body, change) {
    const mine = ++token.current;
    setError("");
    setSaving("Saving…");
    if (change)
      setData((old) => {
        const copy = structuredClone(old);
        change(copy);
        return { ...copy, changed: true };
      });
    queue.current = queue.current.then(async () => {
      try {
        const plan = await api(endpoint, { id, ...body });
        if (mine === token.current) {
          setData(plan);
          setSaving(body.action === "render" ? "" : "Saved");
        }
      } catch (e) {
        setError(e.message);
        setSaving("");
        api(endpoint + "?" + new URLSearchParams({ id })).then(setData, () => {});
      }
    });
  }
  const where = { segment: at.segment, view: at.view };

  function seek(t) {
    const movie = video.current;
    if (!movie || !view) return;
    next.current = { play: false, chain: false };
    movie.pause();
    movie.currentTime = clamp(t - lo, 0, view.range[1] - lo - 0.001);
    setTime(t);
  }
  function skip(delta) {
    const movie = video.current;
    const target = clamp(movie.currentTime + delta, 0, view.range[1] - lo - 0.001);
    if (target + lo < view.window[0] || target + lo >= end) {
      next.current.chain = false;
      movie.pause();
    }
    movie.currentTime = target;
    setTime(target + lo);
  }
  function play() {
    video.current.play().catch((e) => {
      if (e.name !== "AbortError") setError(e.message);
    });
  }
  function open(segmentIndex, viewIndex, start = false, chain = false) {
    const target = data.segments[segmentIndex].views[viewIndex];
    next.current = { play: start, chain };
    if (segmentIndex === at.segment && viewIndex === at.view) {
      if (!loaded) return;
      video.current.currentTime = target.window[0] - target.range[0];
      setTime(target.window[0]);
      if (start) play();
      return;
    }
    video.current?.pause();
    setLoaded(false);
    setFailed(false);
    setAt({ segment: segmentIndex, view: viewIndex });
    setTime(target.window[0]);
  }
  // Every shot of the finished video in order: each kept highlight, then its replays.
  function shots() {
    return data.segments.flatMap((s, i) =>
      s.enabled ? s.views.flatMap((v, j) => (v.used ? [[i, j]] : [])) : [],
    );
  }
  function advance() {
    const order = shots();
    const index = order.findIndex(([s, v]) => s === at.segment && v === at.view);
    const following = order[index + 1];
    if (index < 0 || !following) return (next.current = { play: false, chain: false });
    open(following[0], following[1], true, true);
  }
  following.current = advance;
  function toggle() {
    const movie = video.current;
    if (!movie || !loaded) return;
    if (!movie.paused) {
      next.current.chain = false;
      return movie.pause();
    }
    const t = movie.currentTime + lo;
    if (t < view.window[0] || t >= end - 0.06) movie.currentTime = view.window[0] - lo;
    play();
  }

  // Stop on the last frame of the cut, exactly where the rendered shot ends.
  useEffect(() => {
    if (!playing) return;
    const movie = video.current;
    let frame;
    function tick() {
      const t = movie.currentTime + lo;
      setTime(t);
      if (t >= end) {
        movie.pause();
        if (next.current.chain) following.current();
        return;
      }
      frame = requestAnimationFrame(tick);
    }
    frame = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(frame);
  }, [playing, lo, end]);

  useEffect(() => {
    function key(e) {
      if (document.querySelector("dialog[open]") || !loaded) return;
      if (e.target.matches("input,select,button,a,[role=slider]")) return;
      if (e.code === "Space") {
        e.preventDefault();
        toggle();
      }
      if (e.key === "ArrowLeft" || e.key === "ArrowRight") {
        e.preventDefault();
        seek(video.current.currentTime + lo + (e.key === "ArrowLeft" ? -1 : 1) / FPS);
      }
    }
    document.addEventListener("keydown", key);
    return () => document.removeEventListener("keydown", key);
  });

  if (!data)
    return (
      <LibraryShell
        path=""
        title="Highlights editor"
        error={error}
        onReload={() => location.reload()}
      >
        {!error && (
          <div id="loadingPage" role="status">
            Opening the highlights…
          </div>
        )}
      </LibraryShell>
    );

  const busy = running;
  const names = titles(data.segments);
  const kept = data.segments.filter((s) => s.enabled);
  const total = kept.reduce((n, s) => n + lengthOf(s), 0);
  const role = (v, index) => {
    if (!v.used) return "Not in the video";
    const order = segment.views.slice(0, index).filter((x) => x.used).length;
    return order ? "Replay " + order : "Main view";
  };
  const firstUsed = (s) =>
    Math.max(
      0,
      s.views.findIndex((v) => v.used),
    );

  return (
    <>
      <Head>
        <title>{human(data.name) + " highlights · Touchline"}</title>
      </Head>
      <Header tag="Highlights editor" />
      <main className="wrap highlightsEditor">
        <div className="heading">
          <EditorTitle
            recording={data.recording}
            folder={data.folder}
            title={human(data.name) + " highlights"}
          >
            {amount(kept.length, "highlight")} · {seconds(total)} ·{" "}
            {data.score_time
              ? data.scored
                ? "Score and time shown"
                : "Time shown"
              : "No score or time"}
          </EditorTitle>
          <div className="actions">
            {data.changed && !running && (
              <span className="pendingEdit">Changes are not in the video yet</span>
            )}
            <button
              disabled={!loaded || !kept.length}
              title="Play every shot in order, as the video will be cut"
              onClick={() => {
                const [first] = shots();
                if (first) open(first[0], first[1], true, true);
              }}
            >
              <Icon name="playIcon" />
              Preview edit
            </button>
            <button
              className="lime"
              id="export"
              disabled={busy || !kept.length || saving === "Saving…"}
              title="Render the highlights again with these cuts. The existing video is replaced."
              onClick={() => send({ action: "render" })}
            >
              <Icon name="film" />
              Update {amount(data.targets.length, "video")}
            </button>
          </div>
        </div>
        {(error || data.job) && (
          <div
            role={error || data.job?.error ? "alert" : "status"}
            className={"renderStatus" + (error || data.job?.error ? " failed" : "")}
          >
            <Icon name={error || data.job?.error ? "x" : running ? "clock" : "film"} />
            <span>{error || data.job.message}</span>
          </div>
        )}
        <div className="workspace">
          <section id="player" className="inspecting" ref={screen}>
            <VideoScreen key={src} video={video} onSingle={toggle} onSkip={skip}>
              <video
                id="movie"
                ref={video}
                src={src + "media.mp4"}
                aria-label={view.label}
                preload="auto"
                playsInline
                muted={muted}
                onLoadedMetadata={(e) => {
                  e.currentTarget.currentTime = view.window[0] - lo;
                  setTime(view.window[0]);
                }}
                onLoadedData={() => {
                  setLoaded(true);
                  if (next.current.play) play();
                }}
                onError={() => setFailed(true)}
                onPlay={() => setPlaying(true)}
                onPause={() => setPlaying(false)}
                onSeeked={(e) => setTime(e.currentTarget.currentTime + lo)}
              />
              {(!loaded || failed) && (
                <div id="loading">
                  {failed
                    ? "This view could not be prepared. Check that the camera file is available."
                    : "Preparing " + view.label + "…"}
                </div>
              )}
              <span className="shotLabel">
                {names[at.segment] || "Left out"} · {view.label}
                {view.slow_motion ? " · Slow motion" : ""}
              </span>
            </VideoScreen>
            <div className="controls">
              <Cut
                key={src}
                title={(names[at.segment] || "Left out") + " · " + role(view, at.view)}
                strip={src + "strip.jpg"}
                view={view}
                time={time}
                busy={busy}
                status={saving}
                seek={seek}
                commit={(window) =>
                  send({ action: "window", ...where, window }, (d) => {
                    d.segments[at.segment].views[at.view].window = window;
                  })
                }
                reset={() => {
                  send({ action: "reset", ...where }, (d) => {
                    const v = d.segments[at.segment].views[at.view];
                    v.window = v.original;
                  });
                  seek(view.original[0]);
                }}
                setMarker={
                  data.scored &&
                  segment.kind === "goal" &&
                  view.used &&
                  at.view === firstUsed(segment)
                    ? (marker) =>
                        send({ action: "marker", ...where, marker }, (d) => {
                          d.segments[at.segment].views[at.view].marker = marker;
                        })
                    : null
                }
              />
              <div className="line">
                <button
                  className="icon"
                  id="play"
                  aria-label={playing ? "Pause" : "Play"}
                  title="Play this cut (space)"
                  disabled={!loaded}
                  onClick={toggle}
                >
                  <Icon name={playing ? "pauseIcon" : "playIcon"} />
                </button>
                <button
                  className="icon"
                  title="Previous frame (←)"
                  disabled={!loaded}
                  onClick={() => seek(time - 1 / FPS)}
                >
                  <Icon name="left" />
                </button>
                <button
                  className="icon"
                  title="Next frame (→)"
                  disabled={!loaded}
                  onClick={() => seek(time + 1 / FPS)}
                >
                  <Icon name="right" />
                </button>
                <span id="time">{precise(time)}</span>
                <span className="length">in {view.file}</span>
                <select
                  aria-label="Playback speed"
                  id="speed"
                  defaultValue="1"
                  onChange={(e) => (video.current.playbackRate = Number(e.target.value))}
                >
                  {[0.25, 0.5, 1, 1.5, 2].map((n) => (
                    <option key={n} value={n}>
                      {n}×
                    </option>
                  ))}
                </select>
                <button
                  className="icon"
                  id="volume"
                  title="Mute or unmute"
                  onClick={() => setMuted(!muted)}
                >
                  <Icon name={muted ? "silent" : "sound"} />
                </button>
                <button
                  className="icon"
                  id="full"
                  title="Full screen"
                  onClick={() =>
                    document.fullscreenElement
                      ? document.exitFullscreen()
                      : screen.current.requestFullscreen()
                  }
                >
                  <Icon name="expand" />
                </button>
              </div>
            </div>
          </section>
          <aside>
            <div className="section">
              <div className="line">
                <h2>
                  Views <small>{segment.views.length}</small>
                </h2>
                <span className="length">{names[at.segment] || "Left out"}</span>
              </div>
              <p id="hint">
                {segment.views.length > 1
                  ? "The main view plays first, then each ticked view as a replay. Select a view to trim it."
                  : data.recording
                    ? "Only this camera covers the moment. Group all goals in the match folder to line up other cameras."
                    : "Only one camera has this moment."}
              </p>
              <div className="viewList">
                {segment.views.map((v, index) => (
                  <div
                    key={v.file + index}
                    className={
                      "viewRow" + (index === at.view ? " current" : "") + (v.used ? "" : " unused")
                    }
                  >
                    <button
                      className="viewThumb"
                      title={"Trim " + v.label}
                      onClick={() => open(at.segment, index, true)}
                    >
                      <Photo
                        src={`${endpoint}/${id}/${at.segment}/${index}/thumb.jpg`}
                        loading="lazy"
                      />
                    </button>
                    <button className="viewText" onClick={() => open(at.segment, index)}>
                      <strong title={v.file}>{v.label}</strong>
                      <span>
                        {role(v, index)} · {lengthText(v.window)}
                        {v.slow_motion ? " · Slow" : ""}
                      </span>
                    </button>
                    <button
                      className="icon"
                      title="Play earlier"
                      disabled={busy || index === 0}
                      onClick={() => {
                        send({ action: "move", ...where, view: index, to: index - 1 });
                        if (at.view === index || at.view === index - 1)
                          setAt({ ...at, view: at.view === index ? index - 1 : index });
                      }}
                    >
                      ↑
                    </button>
                    <button
                      className="icon yes"
                      aria-pressed={v.used}
                      disabled={busy || (v.used && usedViews(segment).length === 1)}
                      title={v.used ? "Leave this view out" : "Add this view to the video"}
                      onClick={() =>
                        send({ action: "use", ...where, view: index, used: !v.used }, (d) => {
                          d.segments[at.segment].views[index].used = !v.used;
                        })
                      }
                    >
                      <Icon name="tick" />
                    </button>
                  </div>
                ))}
              </div>
            </div>
            <div className="section outputs">
              <h2>Videos</h2>
              {data.targets.map((target, index) => (
                <div className="line" key={target.name}>
                  <Icon name="film" />
                  <span title={target.name}>{target.name}</span>
                  {target.exists && (
                    <a
                      target="_blank"
                      rel="noopener"
                      href={`${endpoint}/${id}/reel/${index}.mp4?v=${rendered}`}
                    >
                      Watch ↗
                    </a>
                  )}
                </div>
              ))}
            </div>
          </aside>
        </div>
        <div className="line reviewHead">
          <h2>
            Highlights <small>{kept.length}</small>
          </h2>
          <span className="length">Select a highlight to trim it. Untick one to leave it out.</span>
        </div>
        <div id="review">
          {data.segments.map((s, index) => (
            <article
              key={index}
              className={
                "card" + (index === at.segment ? " current" : "") + (s.enabled ? "" : " skip")
              }
            >
              <button
                className="preview"
                title={"Play " + (names[index] || s.name)}
                onClick={() => open(index, firstUsed(s), true)}
              >
                <Photo
                  src={`${endpoint}/${id}/${index}/${firstUsed(s)}/thumb.jpg`}
                  loading="lazy"
                />
                <time>{clockOf(s.name)}</time>
                <Icon name="playIcon" />
              </button>
              <div className={"line touchRow " + (s.enabled ? "keep" : "skip")}>
                <span>
                  {names[index] || "Left out"} · {seconds(lengthOf(s))}
                  {usedViews(s).length > 1 ? " · " + usedViews(s).length + " views" : ""}
                </span>
                <button
                  className="icon yes"
                  aria-pressed={s.enabled}
                  disabled={busy}
                  title={s.enabled ? "Leave out of the video" : "Include in the video"}
                  onClick={() =>
                    send({ action: "enable", segment: index, enabled: !s.enabled }, (d) => {
                      d.segments[index].enabled = !s.enabled;
                    })
                  }
                >
                  <Icon name="tick" />
                </button>
              </div>
            </article>
          ))}
        </div>
      </main>
    </>
  );
}

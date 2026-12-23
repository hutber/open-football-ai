import { useEffect, useState, useRef } from "react";
import { usePlayerSession } from "../lib/usePlayerSession";
import { reviewClips } from "../lib/reviewClips.mjs";
import Head from "next/head";
import { useRouter } from "next/router";
import { api, gameName, gameUrl, playerUrl, queryFor } from "../lib/football";
import { EditorTitle, Header, LibraryShell, Dialog } from "../components/Shell";
import { Icon } from "../components/Icons";
import Video from "../components/player/Video";
import Sidebar from "../components/player/Sidebar";
import Review, { ofKind } from "../components/player/Review";
import Guide from "../components/player/Guide";
import Download from "../components/player/Download";
import Angles from "../components/player/Angles";

export default function PlayerPage() {
  const { isReady, query } = useRouter();
  const path = String(query.path || "");
  return isReady ? <Recording key={path} path={path} requested={query.id} /> : null;
}

function Recording({ path, requested }) {
  const router = useRouter();
  const [scope, setScope] = useState("");
  const [error, setError] = useState("");
  const [revision, reload] = useState(0);
  const [initial, setInitial] = useState(null);
  useEffect(() => {
    const controller = new AbortController();
    api("/api/game?" + queryFor(path), null, { signal: controller.signal })
      .then((game) => {
        if (!game.ready) return router.replace(gameUrl(path));
        if (requested && !game.players.some((p) => p.id === requested))
          return router.replace(gameUrl(path));
        const id = requested || game.active;
        setScope("/g/" + game.key + "/" + (id || "game"));
      })
      .catch((e) => {
        if (!controller.signal.aborted) setError(e.message);
      });
    return () => controller.abort();
  }, [path, requested, revision]);
  function change(id, point) {
    setInitial(point);
    return router.replace(playerUrl(path, id), undefined, { shallow: true, scroll: false });
  }
  if (!scope || error)
    return (
      <LibraryShell
        game
        path={path}
        title="Player highlights"
        error={error}
        onReload={() => {
          setError("");
          reload((v) => v + 1);
        }}
      />
    );
  return <Editor key={scope} {...{ scope, path, initial, change }} />;
}

function Editor({ scope, path, initial, change }) {
  const router = useRouter();
  const { data, player, error, setError, writing, busy, missing, saveStatus, send, trim } =
    usePlayerSession(scope);
  useEffect(() => {
    if (missing) router.replace(gameUrl(path));
  }, [missing, path, router]);
  const [dialog, open] = useState(null);
  const [pending, setPoint] = useState(initial);
  const [pickMode, setPickMode] = useState(false);
  const [selection, select] = useState(null);
  const [near, setNear] = useState(null);
  const [filter, setFilter] = useState("all");
  const [kind, setKind] = useState("");
  const [deleted, setDeleted] = useState([]);
  const [fullWidth, setFullWidth] = useState(false);
  useEffect(() => setFullWidth(localStorage.getItem("touchline.fullWidth") === "1"), []);
  // The player bar sticks to the top; the video and review pane size themselves around its height.
  const ready = !!data;
  useEffect(() => {
    const bar = document.querySelector("main.wide > aside");
    if (!bar) return;
    const main = bar.parentElement;
    const watch = new ResizeObserver(() =>
      main.style.setProperty("--bar", bar.offsetHeight + "px"),
    );
    watch.observe(bar);
    return () => watch.disconnect();
  }, [ready]);
  function toggleFullWidth() {
    localStorage.setItem("touchline.fullWidth", fullWidth ? "0" : "1");
    setFullWidth(!fullWidth);
  }

  const video = useRef(null);
  const controls = useRef(null);
  const events = player?.events || [];
  const passage = selection?.touches ? selection : null;
  const selected = !passage && events.find((e) => e.t === (selection?.t ?? selection));
  const clips = reviewClips(events, data?.duration);
  const visible = (
    filter === "all"
      ? clips
      : reviewClips(
          events.filter((event) => event.status === filter),
          data?.duration,
        )
  ).filter((clip) => ofKind(clip, kind, data?.goals));
  const count = reviewClips(
    events.filter((e) => e.status === "keep"),
    data?.duration,
  ).length;

  const close = () => open(null);

  async function post(action, body = {}) {
    const result = await send(action, body);
    if (!result) return false;
    if (action === "select" || action === "new") {
      await change(result.selected, action === "new" ? pending : null);
    }
    if (action === "track" || action === "save-view") setPoint(null);
    if (action === "mark") setFilter("all");
    if (action === "delete-touch") setDeleted((list) => [...list, body.t]);
    if (action === "restore-touch") setDeleted((list) => list.filter((t) => t !== body.t));
    if (
      action === "delete-touch" &&
      (body.t === selected?.t || passage?.touches.some((e) => e.t === body.t))
    ) {
      video.current.pause();
      select(null);
    }
    return true;
  }
  function choose(point) {
    setPoint(point);
    if (point) {
      select(null);
      video.current.pause();
      video.current.currentTime = point.t;
      if (!player) open("new");
    }
  }
  function togglePickMode() {
    if (pickMode) setPoint(null);
    setPickMode(!pickMode);
  }
  function show(next) {
    if (next?.angles != null) video.current.pause();
    open(next);
  }
  function download(event) {
    const t = video.current.currentTime;
    video.current.pause();
    // Only the displayed clip (including its card shortcut) inherits the player's layout.
    const current = passage || selected;
    const sameClip =
      event && current &&
      event.t === current.t &&
      event.touches?.length === current.touches?.length &&
      (!event.touches || event.touches.every((touch, i) => touch.t === current.touches[i].t));
    const layout = sameClip ? controls.current?.downloadLayout : null;
    open({ event, t, layout, point: pending && Math.abs(pending.t - t) < 0.15 ? pending : null });
  }
  if (!data)
    return (
      <LibraryShell
        game
        path={path}
        title="Player highlights"
        error={error}
        onReload={() => window.location.reload()}
      />
    );
  const shared = { data, player, scope, busy, video, pending, post, choose, open: show, error };
  const matchOnly = !selection?.camera?.keys?.length;
  return (
    <>
      <Head>
        <title>{data.filename + " · Touchline"}</title>
      </Head>
      <Header
        onHelp={() => {
          video.current.pause();
          open("guide");
        }}
      />
      <main className="wrap wide">
        <div className="heading">
          <EditorTitle recording={path} title={gameName(data.filename)}>
            {data.filename} · {data.width} × {data.height}
          </EditorTitle>
          <div className="actions">
            {!!player?.outputs.length && (
              <a
                id="saved"
                target="_blank"
                rel="noopener"
                href={scope + "/reel/" + player.id + "/" + (player.outputs.length - 1) + ".mp4"}
                title={player.outputs.at(-1)}
              >
                View last reel ↗
              </a>
            )}
            <button
              className="lime"
              id="export"
              disabled={busy || !count}
              onClick={() => post("export")}
            >
              <Icon name="download" />
              Export reel <b id="count">{count}</b>
            </button>
          </div>
        </div>
        <Sidebar
          {...shared}
          picking={pickMode && matchOnly}
          matchOnly={matchOnly}
          togglePickMode={togglePickMode}
          busy={busy || saveStatus === "Saving…"}
          writing={writing || saveStatus === "Saving…"}
          onRemoved={() => router.replace(gameUrl(path))}
        />
        <div className={fullWidth ? "studio stacked" : "studio"}>
          <div className="workspace">
            <Video
              {...shared}
              picking={pickMode && matchOnly}
              clips={visible}
              {...{
                controls,
                selected,
                passage,
                camera: selection?.camera,
                select,
                trim: (cut) => trim(selected.t, cut),
                saveStatus,
                download,
                reel: (t) => show({ angles: t }),
                setNear,
                setError,
                fullWidth,
                toggleFullWidth,
              }}
            />
          </div>
          <div className="reviewPane">
            <Review
              {...shared}
              {...{ clips, visible, filter, setFilter, kind, setKind, download }}
              deleted={deleted.filter((t) => player?.deleted_events?.some((e) => e.t === t))}
              dismiss={() => setDeleted([])}
              current={selected?.t ?? passage?.t ?? near}
              camera={selection?.camera}
              toggleCamera={(clip, angle) => controls.current.toggleCamera(clip, angle)}
              showAngles={(event) => controls.current.showAngles(event)}
              play={(event, edit) => controls.current.replay(event, edit)}
            />
          </div>
        </div>
      </main>
      {dialog === "guide" && <Guide close={close} />}
      {(dialog === "rename" || dialog === "new") && (
        <Dialog id="naming" onClose={close} locked={writing}>
          <form
            id="playerForm"
            onSubmit={async (e) => {
              e.preventDefault();
              const name = e.currentTarget.elements.name.value.trim();
              if (name && (await post(dialog, { name }))) close();
            }}
          >
            <h2 id="dialogTitle">{dialog === "new" ? "New player" : "Rename player"}</h2>
            <p>Use a name or a shirt number to label this player's clips.</p>
            <input
              id="name"
              name="name"
              required
              maxLength={48}
              placeholder="Player name"
              autoComplete="off"
              aria-label="Player name"
              autoFocus
              defaultValue={dialog === "rename" ? player.name : ""}
            />
            {error && (
              <p className="error" role="alert">
                {error}
              </p>
            )}
            <div className="actions">
              <button type="button" id="cancel" onClick={close} disabled={writing}>
                Cancel
              </button>
              <button type="submit" className="lime" disabled={writing}>
                Save player
              </button>
            </div>
          </form>
        </Dialog>
      )}
      {dialog?.angles != null &&
        player?.events.some((e) => e.t === dialog.angles && e.angles?.length) && (
          <Angles
            {...shared}
            event={player.events.find((e) => e.t === dialog.angles)}
            close={close}
          />
        )}
      {dialog?.t != null && <Download {...shared} {...dialog} close={close} />}
    </>
  );
}

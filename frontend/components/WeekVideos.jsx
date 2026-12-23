import { useLayoutEffect, useRef, useState } from "react";
import Link from "next/link";
import { amount, api, folderUrl, gameUrl, size } from "../lib/football";
import { Icon } from "./Icons";
import { cleanEdit, useClipJob } from "./ClipJob";

const openGame = (v) => gameUrl(v.path) + (v.game ? "" : "#analyse");
function ClipMenu({ menu, close, tools, run }) {
  const panel = useRef(null);
  const { video, trigger, point } = menu;
  const mode = video ? "file-highlights" : tools.path ? "clips-highlights" : "highlights";
  useLayoutEffect(() => {
    const box = panel.current;
    const rect = trigger.getBoundingClientRect();
    const x = point ? point.x : rect.right - box.offsetWidth;
    const y = point ? point.y : rect.bottom + 6;
    const above = (point ? point.y : rect.top - 6) - box.offsetHeight;
    box.style.left = Math.max(8, Math.min(x, innerWidth - box.offsetWidth - 8)) + "px";
    box.style.top = Math.max(8, y + box.offsetHeight > innerHeight - 8 ? above : y) + "px";
    box.querySelector("button").focus({ preventScroll: true });
    function outside(e) {
      if (!box.contains(e.target) && !trigger.contains(e.target)) close(null);
    }
    function dismiss() {
      close(null);
    }
    const initialScroll = window.scrollY;
    function onScroll() {
      if (initialScroll !== window.scrollY) dismiss();
    }
    document.addEventListener("pointerdown", outside);
    window.addEventListener("resize", dismiss);
    window.addEventListener("scroll", onScroll);
    return () => {
      document.removeEventListener("pointerdown", outside);
      window.removeEventListener("resize", dismiss);
      window.removeEventListener("scroll", onScroll);
    };
  }, [menu, close, trigger, point]);

  function keys(e) {
    if (e.key === "Escape") {
      close(null);
      trigger.focus({ preventScroll: true });
    }
    if (["ArrowDown", "ArrowUp"].includes(e.key)) {
      e.preventDefault();
      const items = [...panel.current.querySelectorAll("button, a")];
      items[
        (items.indexOf(document.activeElement) + (e.key === "ArrowDown" ? 1 : -1) + items.length) %
          items.length
      ].focus();
    }
  }

  return (
    <div
      ref={panel}
      className="clipMenu"
      role="group"
      aria-label="Football clips"
      onKeyDown={keys}
      onBlur={(e) => {
        if (!e.currentTarget.contains(e.relatedTarget) && e.relatedTarget !== trigger) close(null);
      }}
    >
      {video && (
        <>
          <strong title={video.name}>{video.name}</strong>
          <button onClick={() => run("file-goals", video.path)}>
            <Icon name="scissors" />
            Generate goal clips
          </button>
          <Link prefetch={false} href={openGame(video)}>
            <Icon name="shirt" />
            Player highlights (Veo)
          </Link>
        </>
      )}
      <strong>
        {video
          ? "Highlights from this video"
          : tools.path
            ? tools.loose
              ? "From " + amount(tools.loose, "goal clip")
              : "From grouped goals"
            : "Highlights from this folder"}
      </strong>
      <button onClick={() => run(mode, video?.path)}>
        <Icon name="clock" />
        With score/time
      </button>
      <button onClick={() => run(mode + "-plain", video?.path)}>
        <Icon name="film" />
        Without score/time
      </button>
      {video && (
        <>
          <strong>Existing highlights</strong>
          <button onClick={() => run("file-score", video.path)}>
            <Icon name="plus" />
            <span>
              Add score/time to this video
              <small>
                {video.breakdown ? "Use saved goal times" : "Check or enter goal times"}
              </small>
            </span>
          </button>
        </>
      )}
    </div>
  );
}

export function WeekVideos({ data, videos, VideoOrigin, onRefresh }) {
  const { path, clip_tools: tools = {} } = data;
  const [menu, setMenu] = useState(null);
  const { busy, run: start, status } = useClipJob(path, data.clip_job, onRefresh);
  function run(action, target) {
    setMenu(null);
    return start(action, target);
  }
  function toggle(e, video) {
    const trigger = e.currentTarget;
    setMenu(menu?.trigger === trigger ? null : { trigger, video });
  }
  function context(e, video) {
    if (!video.clip_actions || busy) return;
    e.preventDefault();
    const trigger = e.currentTarget.querySelector(".clipTrigger");
    const point = e.clientX || e.clientY ? { x: e.clientX, y: e.clientY } : null;
    setMenu({ video, trigger, point });
  }

  const entry = data.game_entry;
  const place = { match: 0, camera: 1, export: 2 };
  const inGame = entry
    ? videos.filter((v) => v.in_game).sort((a, b) => place[a.in_game.kind] - place[b.in_game.kind])
    : [];
  const others = entry ? videos.filter((v) => !v.in_game) : videos;
  const [dragging, setDragging] = useState(null);
  const [over, setOver] = useState(null);
  const [moving, setMoving] = useState(false);
  // The match recording stays. Everything else can be moved in or out of the game.
  const movable = (v) => !!entry && v.in_game?.kind !== "match" && v.in_game?.kind !== "export";
  async function move(video, included) {
    setMoving(true);
    try {
      await api("/api/folder-game", { path, video, included });
      onRefresh();
    } catch (err) {
      window.alert(err.message);
    } finally {
      setMoving(false);
    }
  }
  const held = useRef(null);
  function allow(e, where) {
    const name = held.current;
    if (!name) return;
    const inside = inGame.some((v) => v.name === name);
    if ((where === "in") === inside) return;
    e.preventDefault();
    e.dataTransfer.dropEffect = "move";
    if (over !== where) setOver(where);
  }
  function drop(e, included) {
    e.preventDefault();
    const name = held.current;
    held.current = null;
    setOver(null);
    setDragging(null);
    if (name) move(name, included);
  }
  const leave = (e) => !e.currentTarget.contains(e.relatedTarget) && setOver(null);
  const row = (v) => (
            <div
              key={v.path}
              className={"videoItem" + (dragging === v.name ? " dragging" : "")}
              draggable={movable(v)}
              onDragStart={(e) => {
                e.dataTransfer.setData("text/plain", v.name);
                e.dataTransfer.effectAllowed = "move";
                held.current = v.name;
                // Chrome drops the drag at once if the page changes while it starts.
                setTimeout(() => held.current === v.name && setDragging(v.name), 0);
              }}
              onDragEnd={() => {
                held.current = null;
                setDragging(null);
                setOver(null);
              }}
              onContextMenu={(e) => context(e, v)}
            >
              <div className="videoRow">
                <Icon name="file" />
                <div className="videoLabel">
                  <span className="fileName">{v.name}</span>
                  {v.goals_path && (
                    <Link
                      className="savedClips"
                      href={folderUrl(v.goals_path)}
                      title={"View goal clips from " + v.name}
                    >
                      <Icon name="folder" />
                      {amount(v.goal_count, "goal clip")}
                    </Link>
                  )}
                  {v.clip_actions && cleanEdit(v) && (
                    <button
                      className="addScore"
                      disabled={busy}
                      title={v.breakdown ? "Use saved goal times" : "Add a scoreboard to a copy"}
                      onClick={() => run("file-score", v.path)}
                    >
                      <Icon name="clock" />
                      Add score/time
                    </button>
                  )}
                  <VideoOrigin path={v.path} />
                </div>
                <span className="ext">{v.name.split(".").at(-1).toUpperCase()}</span>
                <span className="size">{size(v.size)}</span>
                {v.in_game ? (
                  <span className="gameRole" title={v.in_game.why || "The game is analysed from this recording"}>
                    <b>
                      {v.in_game.kind === "match"
                        ? "Match recording"
                        : v.in_game.kind === "export"
                          ? "Export"
                          : "Camera"}
                    </b>
                    {v.in_game.why && <small>{v.in_game.why}</small>}
                  </span>
                ) : (
                  <Link prefetch={false} href={openGame(v)} title={v.name} className="analyseLink">
                    <b>
                      {!v.game
                        ? "Analyse"
                        : v.game.busy
                          ? v.game.team === null
                            ? "Checking"
                            : v.game.percent + "%"
                          : v.game.needs_team
                            ? "Choose team"
                            : v.game.complete
                              ? "Open game"
                              : "Resume"}
                    </b>
                    <Icon name="go" />
                  </Link>
                )}
                {movable(v) && (
                  <button
                    type="button"
                    className="moveVideo"
                    disabled={moving}
                    title={
                      v.in_game
                        ? "Take this video out of the game. You can also drag it out."
                        : "Add this video to the game. You can also drag it in."
                    }
                    onClick={() => move(v.name, !v.in_game)}
                  >
                    {v.in_game ? "Take out" : "Add to game"}
                  </button>
                )}
              </div>
              {v.clip_actions && (
                <button
                  className="clipTrigger"
                  disabled={busy}
                  aria-expanded={menu?.video === v}
                  aria-label={"Football clips for " + v.name}
                  onClick={(e) => toggle(e, v)}
                >
                  <Icon name="scissors" />
                  Clips
                  <Icon name="go" />
                </button>
              )}
            </div>
  );

  return (
    <section id="videoSection">
      <div className="titleLine videoHeading">
        <div className="clipTools">
          <h2>
            Videos <small id="numVideos">{videos.length}</small>
          </h2>
          {tools.path && tools.path !== path && (
            <Link className="savedClips" href={folderUrl(tools.path)}>
              <Icon name="folder" />
              {tools.loose ? amount(tools.loose, "goal clip") : "Grouped goals"}
            </Link>
          )}
        </div>
        <div className="clipTools">
          {tools.recordings && (
            <>
              <button
                disabled={busy}
                onClick={() => run("here")}
                title="Save goals, action and reactions as individual videos from this folder"
              >
                <Icon name="scissors" />
                Generate clips
              </button>
              <button
                disabled={busy}
                onClick={() => run("match")}
                title="Group goals from all camera angles in this folder"
              >
                <Icon name="pitch" />
                Group all goals
              </button>
            </>
          )}
          {(tools.path || tools.recordings) && (
            <button
              className="lime"
              disabled={busy}
              onClick={(e) => toggle(e)}
              aria-expanded={!!menu && !menu.video}
            >
              <Icon name="film" />
              Highlights
              <Icon name="go" />
            </button>
          )}
        </div>
      </div>
      {status}
      {videos.length > 0 && (
        <div id="videos" className={entry ? "grouped" : undefined}>
          {entry && (
            <div
              className={"gameEntry" + (over === "in" ? " over" : "")}
              onDragOver={(e) => allow(e, "in")}
              onDragLeave={leave}
              onDrop={(e) => drop(e, true)}
            >
              <div className="gameHead">
                <Icon name="pitch" />
                <div>
                  <b>Game</b>
                  <span>
                    {amount(inGame.length, "video")} · drag a video in or out
                    {!entry.lined_up && " · not lined up yet, so every video here is assumed to be this match"}
                  </span>
                </div>
                <Link prefetch={false} href={gameUrl(entry.path) + (entry.game ? "" : "#analyse")} className="analyseLink">
                  <b>
                    {!entry.game
                      ? "Analyse game"
                      : entry.game.busy
                        ? entry.game.team === null
                          ? "Checking"
                          : entry.game.percent + "%"
                        : entry.game.needs_team
                          ? "Choose team"
                          : entry.game.complete
                            ? "Open game"
                            : "Resume"}
                  </b>
                  <Icon name="go" />
                </Link>
              </div>
              {inGame.map(row)}
            </div>
          )}
          <div
            className={"otherVideos" + (over === "out" ? " over" : "") + (entry ? " target" : "")}
            onDragOver={(e) => entry && allow(e, "out")}
            onDragLeave={leave}
            onDrop={(e) => entry && drop(e, false)}
          >
            {entry && (
              <p className="otherHead">
                {others.length
                  ? "Not part of this game · drag a video here to take it out"
                  : "Drag a video here to take it out of the game"}
              </p>
            )}
            {others.map(row)}
          </div>
        </div>
      )}
      {menu && !busy && <ClipMenu menu={menu} tools={tools} close={setMenu} run={run} />}
    </section>
  );
}

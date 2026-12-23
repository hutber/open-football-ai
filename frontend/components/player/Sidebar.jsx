import { useEffect, useRef, useState } from "react";
import { Icon } from "../Icons";
import { Photo } from "../Shell";
import { RemovePlayer } from "../Roster";
import { stamp } from "../../lib/football";
import Profile from "./Profile";

function Shirt({ item, scope, selected, restore, checked, choose, writing, change }) {
  const title = item.profile
    ? item.number >= 0.86
      ? "Similar back number"
      : "Similar player view"
    : "Check shirt";
  return (
    <div className="shirtTile">
      <button
        className={
          "shot" +
          (item.profile || item.shared ? " appearance" : "") +
          (selected ? " selected" : "")
        }
        title={title + " at " + stamp(item.t) + (checked ? " · scanned" : "")}
        onClick={() => choose(item)}
      >
        <Photo
          src={
            scope +
            (item.profile ? "/sighting/" : item.shared ? "/shirt-photo/" : "/number/") +
            item.index
          }
          alt={item.profile ? "Possible appearance" : "Shirt number"}
        />
        <time>{stamp(item.t)}</time>
        {item.profile && item.ball && <span className="ballBadge">Ball</span>}
        {checked && (
          <i>
            <Icon name="tick" />
          </i>
        )}
      </button>
      <button
        className={"shirtAction " + (restore ? "restore" : "remove")}
        title={(restore ? "Restore shirt" : "Remove shirt") + " at " + stamp(item.t)}
        disabled={writing}
        onClick={() => change(item, restore)}
      >
        <Icon name={restore ? "restore" : "cross"} />
      </button>
    </div>
  );
}

function hint(player, pending, removed, picking, matchOnly) {
  if (removed) return "Removed at " + stamp(pending.t) + ". Restore this shirt to track it again.";
  if (pending)
    return "Selected at " + stamp(pending.t) + ". Check the shirt before tracking this passage.";
  if (!matchOnly) return "Show the match camera on its own to select a player.";
  if (!picking) return "Click the video to play or pause. Turn on Select player to pick a shirt.";
  if (!player) return "Click a shirt in the video to name your first player.";
  if (player.reference)
    return "Click a shirt in the video or choose a similar shirt below to follow another passage.";
  return "Click the player’s shirt. A clear back view helps find their number across the match.";
}

export default function Sidebar(props) {
  const { player, data, video, pending, busy, choose, post, scope, open, error } = props;
  const { picking, matchOnly, togglePickMode, writing } = props;
  const [similar, setSimilar] = useState(false);
  const [history, setHistory] = useState(false);
  const [position, setPosition] = useState(0);
  const [previous, setPrevious] = useState(0);
  const matches = player?.matches || [];
  const sightings = player?.sightings || [];
  const discarded = player?.removed_shirts || [];
  const canSwitch = !!sightings.length || discarded.some((s) => s.profile);
  const matchView = canSwitch && !similar;
  const removed = discarded.filter((s) => !!s.profile === matchView);
  const restore = history && removed.length > 0;
  const list = restore ? removed : matchView ? sightings : matches;
  // Two rows of four in the narrow sidebar. One full row when the panel spans the page.
  const grid = useRef(null);
  const [size, setSize] = useState(8);
  useEffect(() => {
    const measure = () =>
      setSize(Math.max(8, getComputedStyle(grid.current).gridTemplateColumns.split(" ").length));
    const observer = new ResizeObserver(measure);
    observer.observe(grid.current);
    return () => observer.disconnect();
  }, []);
  const pages = Math.ceil(list.length / size);
  const page = Math.max(0, Math.min(position, pages - 1));
  const checked = (item) =>
    item.profile ? item.checked : player.checked.some((t) => Math.abs(t - item.t) <= 3);
  const left = matches.filter((s) => !checked(s)).length;
  const selected =
    pending?.index != null && list.find((s) => s.index === pending.index && s.t === pending.t);
  const disabled = busy || !player || !pending || (restore && selected);
  function toggleHistory() {
    if (!restore) setPrevious(page);
    setPosition(restore ? previous : 0);
    setHistory(!restore);
    if (pending?.index != null) choose(null);
  }
  async function change(item, undo) {
    if (await post(undo ? "restore-shirt" : "remove-shirt", { index: item.index, t: item.t })) {
      if (selected === item) choose(null);
      if (restore && removed.length === 1) toggleHistory();
    }
  }
  function nearest() {
    const now = video.current.currentTime;
    const closest = list.reduce((a, b) => (Math.abs(a.t - now) < Math.abs(b.t - now) ? a : b));
    setPosition(Math.floor(list.indexOf(closest) / size));
    choose(closest);
  }
  function switchList(showSimilar) {
    setSimilar(showSimilar);
    setPosition(0);
    setHistory(false);
    if (pending?.index != null) choose(null);
  }
  return (
    <aside>
      <div className="section">
        <div className="line">
          <h2>Player</h2>
          <button
            id="new"
            className="flat"
            disabled={busy || !data.ready}
            onClick={() => open("new")}
          >
            <Icon name="plus" />
            New player
          </button>
        </div>
        <div className="choose">
          <Icon name="shirt" />
          <select
            aria-label="Selected player"
            id="players"
            value={player?.id || ""}
            disabled={busy || !data.players.length}
            onChange={(e) => post("select", { player: e.target.value })}
          >
            {!player && <option value="">Choose a player</option>}
            {data.players.map((p) => (
              <option value={p.id} key={p.id}>
                {p.name}
                {p.position && " · " + p.position}
              </option>
            ))}
          </select>
          <button
            className="icon"
            id="edit"
            title="Rename player"
            disabled={writing || !data.ready || !player}
            onClick={() => open("rename")}
          >
            <Icon name="pen" />
          </button>
          {player && (
            <RemovePlayer
              gameKey={data.key}
              player={player}
              disabled={busy}
              onRemoved={props.onRemoved}
            />
          )}
        </div>
        {player && (
          <Profile
            {...props}
            pending={restore && selected ? null : pending}
            scan={async () => {
              if (await post("scan-match")) switchList(false);
            }}
          />
        )}
        <div className="line shirtLinks">
          {player?.reference && (
            <button className="flat" id="original" onClick={() => choose(player.reference)}>
              View reference · {stamp(player.reference.t)}
            </button>
          )}
          {selected && (
            <button
              className={restore ? "flat" : "flat remove"}
              id="selectedShirt"
              disabled={writing}
              onClick={() => change(selected, restore)}
            >
              <Icon name={restore ? "restore" : "cross"} />
              {restore ? "Restore shirt" : "Wrong shirt"}
            </button>
          )}
          <button
            type="button"
            className="flat"
            id="pickPlayer"
            role="switch"
            aria-checked={picking}
            aria-describedby="hint"
            disabled={!data.ready || !matchOnly}
            onClick={togglePickMode}
          >
            Select player
            <span aria-hidden="true" />
          </button>
        </div>
        <p id="hint">
          {data.scan_warning || hint(player, pending, restore && selected, picking, matchOnly)}
        </p>
        <div className="line">
          <button
            className="secondary"
            id="track"
            disabled={!!disabled}
            onClick={() => post("track", pending)}
          >
            <Icon name="target" />
            Track here
          </button>
          <button
            id="reference"
            title="Track this player and search for matching shirt numbers"
            disabled={!!disabled}
            onClick={() => post("track", { ...pending, reference: true })}
          >
            Use as reference
          </button>
        </div>
        <div id="feedback" role="status" className={data.busy ? "busy" : ""}>
          <span id="message" className={error || data.error ? "error" : ""}>
            {error || data.error || data.message}
          </span>
          {data.busy && (
            <button id="stop" onClick={() => post("stop")}>
              Stop
            </button>
          )}
        </div>
      </div>
      <div className="section matches">
        <div className="line">
          <h2>
            <span id="shirtHeading">
              {restore ? "Removed" : matchView ? "Match sightings" : "Similar shirts"}
            </span>{" "}
            <small id="total">{list.length}</small>
          </h2>
          <button
            id="prev"
            className="icon"
            title="Previous shirts"
            disabled={!page}
            onClick={() => setPosition(page - 1)}
          >
            <Icon name="left" />
          </button>
          <span id="page">{pages ? page + 1 + " / " + pages : ""}</span>
          <button
            id="next"
            className="icon"
            title="Next shirts"
            disabled={page + 1 >= pages}
            onClick={() => setPosition(page + 1)}
          >
            <Icon name="right" />
          </button>
        </div>
        <div id="grid" ref={grid}>
          {list.slice(page * size, page * size + size).map((item) => (
            <Shirt
              key={item.index}
              {...{ item, scope, restore, choose, writing, change }}
              checked={checked(item)}
              selected={selected === item}
            />
          ))}
          {!list.length && (
            <div className="empty">
              {removed.length
                ? "All suggestions removed. You can restore shirts below."
                : "Choose a clear shirt number as your reference to find other sightings."}
            </div>
          )}
        </div>
        {!restore && canSwitch && (
          <div className="line" id="sightingLinks">
            <button className="flat" id="switchMatches" onClick={() => switchList(matchView)}>
              {matchView
                ? "Similar shirts (" + matches.length + ")"
                : "Match sightings (" + sightings.length + ")"}
            </button>
            {matchView && !!list.length && (
              <button
                className="flat"
                id="nearestSighting"
                title="Jump to the sighting closest to the current time"
                onClick={nearest}
              >
                <Icon name="target" />
                Nearest sighting
              </button>
            )}
          </div>
        )}
        {!!removed.length && (
          <div className="line" id="shirtHistory">
            <button className="flat" id="toggleRemoved" onClick={toggleHistory}>
              {restore
                ? matchView
                  ? "Back to match sightings"
                  : "Back to similar shirts"
                : "Removed (" + removed.length + ")"}
            </button>
            {!restore && (
              <button
                className="flat"
                id="undoShirt"
                title={"Restore shirt at " + stamp(removed.at(-1).t)}
                disabled={writing}
                onClick={() => change(removed.at(-1), true)}
              >
                <Icon name="restore" />
                Undo last
              </button>
            )}
          </div>
        )}
        {!matchView && !restore && (
          <button
            id="scan"
            disabled={busy || !left || !!data.scan_warning}
            onClick={() => post("scan")}
          >
            <Icon name="search" />
            <span id="scanText">
              {left
                ? "Scan " + left + " sightings"
                : matches.length
                  ? "All sightings checked"
                  : removed.length
                    ? "No shirts to scan"
                    : "Scan for touches"}
            </span>
          </button>
        )}
      </div>
    </aside>
  );
}

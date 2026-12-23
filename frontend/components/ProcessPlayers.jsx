import { useState } from "react";
import { Icon } from "./Icons";
import { Dialog, Photo } from "./Shell";
import { amount, api, gameApi } from "../lib/football";

const outputs = { highlights: "Highlights", stats: "Stats" };
function unavailable(p) {
  return p.scan_warning || (!p.views && !p.touches ? "Save a player view first" : "");
}

export function ProcessPlayers({ game, close, started }) {
  const { choices, can_queue, cameras } = game.processing;
  const [picks, setPicks] = useState(choices);
  const [exportReels, setExport] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const available = game.players.filter((p) => !unavailable(p));
  const active = available.filter((p) => picks[p.id]?.stats || picks[p.id]?.highlights);
  const cached = active.filter((p) => p.scanned || !p.views).length;
  const clips = active.filter((p) => picks[p.id].highlights);
  const stats = active.filter((p) => picks[p.id].stats);
  const locked = saving || (game.busy && !can_queue) || !game.team;
  const hasSaved = game.players.some((p) => choices[p.id]?.stats || choices[p.id]?.highlights);
  function toggle(players, key, value) {
    setPicks((old) => {
      const next = { ...old };
      for (const p of players) next[p.id] = { ...old[p.id], [key]: value };
      return next;
    });
  }
  async function submit(e) {
    e.preventDefault();
    if (locked) return;
    setSaving(true);
    setError("");
    try {
      const players = game.players.map((p) => ({
        id: p.id,
        highlights: clips.includes(p),
        stats: stats.includes(p),
      }));
      const next = await api(gameApi(game.key) + "/process", {
        players,
        export: exportReels && !!clips.length,
      });
      started(next);
    } catch (e) {
      setError(e.message);
      setSaving(false);
    }
  }
  return (
    <Dialog id="processDialog" aria-labelledby="processTitle" locked={saving} onClose={close}>
      <form onSubmit={submit}>
        <div className="titleLine">
          <h2 id="processTitle">Process game</h2>
          <button
            className="icon"
            type="button"
            aria-label="Close"
            disabled={saving}
            onClick={close}
          >
            <Icon name="x" />
          </button>
        </div>
        <p>Choose players for highlights, stats or both. Each player’s touches are scanned once.</p>
        {!game.team ? (
          <div className="blank">Choose a team on the game page first.</div>
        ) : !game.players.length ? (
          <div className="blank">Add players from Suggested numbers or New player to start.</div>
        ) : (
          <>
            <div className="pickGrid" role="group" aria-label="Player selections">
              <div className="pickRow pickHead">
                <strong>
                  Players{" "}
                  <small>
                    {active.length} / {game.players.length}
                  </small>
                </strong>
                {Object.entries(outputs).map(([field, label]) => {
                  const all = !!available.length && available.every((p) => picks[p.id]?.[field]);
                  return (
                    <button
                      type="button"
                      key={field}
                      disabled={locked || !available.length}
                      aria-pressed={all}
                      onClick={() => toggle(available, field, !all)}
                    >
                      {label} <small>{all ? "Clear" : "Select all"}</small>
                    </button>
                  );
                })}
              </div>
              {game.players.map((p) => {
                const reason = unavailable(p);
                const identity = [p.number && "#" + p.number, p.name, p.position]
                  .filter(Boolean)
                  .join(" · ");
                return (
                  <div key={p.id} className="pickRow">
                    <div className="pickName">
                      <div className="playerPhoto">
                        <Icon name="shirt" />
                        {p.photo && (
                          <Photo src={gameApi(game.key) + "/profile/" + p.id + "/" + p.photo} />
                        )}
                      </div>
                      <div>
                        <strong>
                          {p.number && <b>#{p.number} </b>}
                          {p.name}
                        </strong>
                        <small>
                          {[
                            p.position,
                            p.kit,
                            reason ||
                              (p.scanned
                                ? p.touches + (p.touches === 1 ? " touch saved" : " touches saved")
                                : p.views
                                  ? "Needs scan"
                                  : "Manual touches"),
                          ]
                            .filter(Boolean)
                            .join(" · ")}
                        </small>
                      </div>
                    </div>
                    {Object.entries(outputs).map(([field, label]) => (
                      <label key={field}>
                        <input
                          type="checkbox"
                          disabled={locked || !!reason}
                          aria-label={identity + " · " + label}
                          checked={!reason && !!picks[p.id]?.[field]}
                          onChange={(e) => toggle([p], field, e.target.checked)}
                        />
                      </label>
                    ))}
                  </div>
                );
              })}
            </div>
            <div className="processOptions">
              <div>
                <Icon name="film" />
                <span>
                  <strong>Highlights</strong> prepares clips for review in each player’s editor.
                </span>
              </div>
              {clips.length > 0 && (
                <label className="autoExport">
                  <input
                    type="checkbox"
                    checked={exportReels}
                    disabled={locked}
                    onChange={(e) => setExport(e.target.checked)}
                  />
                  Also export a reel for each player using included touches only
                </label>
              )}
              <div>
                <Icon name="pitch" />
                <span>
                  <strong>Stats</strong> estimates touches, passes, duels and losses. Check the
                  results against the video.
                </span>
              </div>
              <div>
                <Icon name="clock" />
                <span>
                  {cameras.length
                    ? amount(cameras.length, "synced camera") + " available for close views."
                    : "Match camera only. Use Group all goals in folder to sync other cameras."}
                </span>
              </div>
            </div>
            <div className="batchSummary" aria-live="polite">
              <b>
                {active.length - cached} new scans · {cached} reused
              </b>
              <span>
                {clips.length} highlights · {stats.length} stats
              </span>
            </div>
            {game.busy && (
              <p role="status">
                {can_queue
                  ? "Selected players will run as soon as the game scan finishes."
                  : "A job is running. Wait for it to finish or use Stop on the game page."}
              </p>
            )}
          </>
        )}
        {(error || game.processing.error) && <p role="alert">{error || game.processing.error}</p>}
        <div className="actions">
          <button type="button" onClick={close} disabled={saving}>
            Cancel
          </button>
          <button
            id="submitProcess"
            className="lime"
            disabled={locked || (!active.length && !hasSaved)}
          >
            {saving
              ? "Saving…"
              : !active.length && hasSaved
                ? "Clear choices"
                : game.busy && can_queue
                  ? "Queue players"
                  : "Process game"}{" "}
            <Icon name="arrow" />
          </button>
        </div>
      </form>
    </Dialog>
  );
}

export function PlayerResults({ game, player: p, show }) {
  const choice = game.processing?.choices[p.id];
  const result = game.processing?.results[p.id];
  if (!choice?.highlights && !choice?.stats && !choice?.has_stats && !result) return null;
  return (
    <div className="resultBar">
      <span className={result?.state} role="status">
        {result?.note ||
          [choice?.highlights && "Highlights", choice?.stats && "Stats"]
            .filter(Boolean)
            .join(" · ")}
      </span>
      {choice?.highlights && p.reels > 0 && (
        <a
          href={"/g/" + game.key + "/" + p.id + "/reel/" + p.id + "/" + (p.reels - 1) + ".mp4"}
          target="_blank"
          rel="noopener"
        >
          View reel ↗
        </a>
      )}
      {choice?.has_stats && (
        <button className="flat" onClick={show} aria-label={"View stats for " + p.name}>
          View stats <Icon name="go" />
        </button>
      )}
    </div>
  );
}

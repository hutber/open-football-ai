import { useEffect, useState } from "react";
import Link from "next/link";
import { api, playerUrl, stamp } from "../lib/football";
import { Dialog } from "./Shell";
import { Icon } from "./Icons";

const actions = {
  touch: "Touch",
  pass_complete: "Completed pass",
  pass_missed: "Missed pass",
  assist: "Assist",
  shot: "Shot",
  goal: "Goal",
  tackle: "Tackle",
  interception: "Interception",
  recovery: "Recovery",
};
const parts = {
  unknown: "Unclear",
  left: "Left foot",
  right: "Right foot",
  head: "Head",
  other: "Other",
};
const duels = { unknown: "None / unclear", won: "Won", lost: "Lost" };

function Totals({ totals: t, seen }) {
  const fraction = (n, total) => (total ? n + " / " + total : "—");
  const tagged = (n) => n || (t.pending ? "—" : 0);
  const values = [
    ["Touches", t.touches],
    ["Passes completed", fraction(t.completed, t.passes)],
    ["Pass accuracy", t.accuracy === null ? "—" : t.accuracy + "%"],
    ["Balls lost", tagged(t.losses)],
    ["Duels won", fraction(t.won, t.won + t.lost)],
    ["Headers won", fraction(t.headers_won, t.headers)],
    ["Left foot", tagged(t.left)],
    ["Right foot", tagged(t.right)],
    ["Goals", tagged(t.goals)],
    ["Shots", tagged(t.shots)],
    ["Assists", tagged(t.assists)],
    ["Tackles", tagged(t.tackles)],
    ["Interceptions", tagged(t.interceptions)],
    ["On screen", seen ? Math.round(seen / 60) + " min" : "—"],
    ["To check", t.pending],
  ];
  return (
    <dl className="statTotals">
      {values.map(([k, v]) => (
        <div key={k}>
          <dt>{k}</dt>
          <dd>{v}</dd>
        </div>
      ))}
    </dl>
  );
}

function Pitch({ events, event, update, disabled }) {
  const points = events.filter((e) => e.verdict === "confirmed" && e.pitch_x != null);
  function place(e) {
    const r = e.currentTarget.getBoundingClientRect();
    const part = (n) => Math.min(1, Math.max(0, n));
    update({
      pitch_x: part((e.clientX - r.left) / r.width),
      pitch_y: part((e.clientY - r.top) / r.height),
    });
  }
  return (
    <>
      <div className="pitchTitle">
        <strong>Touch heatmap · {points.length} placed</strong>
        <button
          type="button"
          className="flat"
          disabled={disabled || event.pitch_x == null}
          onClick={() => update({ pitch_x: null, pitch_y: null })}
        >
          Clear point
        </button>
      </div>
      <button
        type="button"
        className="eventPitch"
        aria-label="Set pitch position for this touch"
        disabled={disabled}
        onClick={(e) => (e.detail ? place(e) : update({ pitch_x: 0.5, pitch_y: 0.5 }))}
        onKeyDown={(e) => {
          const move = {
            ArrowLeft: [-1, 0],
            ArrowRight: [1, 0],
            ArrowUp: [0, -1],
            ArrowDown: [0, 1],
          }[e.key];
          if (!move) return;
          e.preventDefault();
          const shift = (v, i) => Math.min(1, Math.max(0, (v ?? 0.5) + move[i] * 0.02));
          update({ pitch_x: shift(event.pitch_x, 0), pitch_y: shift(event.pitch_y, 1) });
        }}
      >
        <svg viewBox="0 0 105 68" aria-hidden="true">
          <defs>
            <radialGradient id="heatSpot">
              <stop stopColor="#ff853c" stopOpacity=".93" />
              <stop offset=".46" stopColor="#f9da37" stopOpacity=".58" />
              <stop offset="1" stopColor="#bbec53" stopOpacity="0" />
            </radialGradient>
          </defs>
          <g stroke="#c7e7d8" strokeWidth=".42" opacity=".8">
            <rect x=".3" y=".3" width="104.4" height="67.4" />
            <path d="M52.5 0v68M0 14h16.5v40H0M105 14H88.5v40H105M0 25h5.5v18H0M105 25h-5.5v18h5.5" />
            <circle cx="52.5" cy="34" r="9.15" />
            <circle cx="52.5" cy="34" r=".55" fill="white" />
          </g>
          {points.map((a) => (
            <circle
              key={a.time_us}
              cx={a.pitch_x * 105}
              cy={a.pitch_y * 68}
              r="9"
              stroke="none"
              fill="url(#heatSpot)"
            />
          ))}
          {event.pitch_x != null && (
            <circle
              cx={event.pitch_x * 105}
              cy={event.pitch_y * 68}
              r="1.8"
              strokeWidth=".6"
              stroke="white"
              fill="#141619"
            />
          )}
        </svg>
      </button>
      <p>
        Click the pitch to place this touch. Use the same end for each goal throughout the game.
      </p>
    </>
  );
}

function EventReview({ event, events, scope, save, disabled, duration }) {
  const [edit, setEdit] = useState(event);
  const [camera, setCamera] = useState(-1);
  const update = (patch) => setEdit((old) => ({ ...old, ...patch }));
  const t = event.evidence.source_time ?? event.time_us / 1e6;
  const start = Math.max(0, t - 4),
    end = Math.min(duration, t + 4);
  const cameras = event.evidence.angles;
  return (
    <div className="statWork">
      <div>
        <video
          key={camera}
          controls
          playsInline
          muted
          autoPlay
          src={
            camera === -1
              ? scope + "/media#t=" + start + "," + end
              : scope + "/angle/" + t + "/" + camera + ".mp4"
          }
          onTimeUpdate={(e) => {
            const v = e.currentTarget;
            if (camera === -1 && v.currentTime >= end && !v.paused) v.pause();
          }}
        />
        <div className="statCameras">
          <strong>{stamp(t)}</strong>
          <button
            type="button"
            className="flat"
            onClick={(e) => {
              const v = e.currentTarget.closest(".statWork").querySelector("video");
              v.currentTime = camera === -1 ? start : 0;
              v.play().catch(() => {});
            }}
          >
            Replay
          </button>
          {!!cameras.length && (
            <select
              aria-label="Camera"
              value={camera}
              onChange={(e) => setCamera(Number(e.target.value))}
            >
              <option value="-1">Match camera</option>
              {cameras.map((a, i) => (
                <option key={a.file} value={i}>
                  {a.label}
                </option>
              ))}
            </select>
          )}
        </div>
        {edit.verdict === "pending" && (
          <p className="estimateNote">
            {event.evidence.estimate?.reason || "Check the contact in the video."}
            {event.confidence != null && (
              <>
                {" "}
                Estimate · contact {Math.round(100 * event.confidence)}%
                {event.identity != null && " · player " + Math.round(100 * event.identity) + "%"}
              </>
            )}
          </p>
        )}
        <div className="statFields">
          {[
            [actions, "action", "Action"],
            [parts, "body_part", "Contact"],
            [duels, "duel", "Duel"],
          ].map(([list, k, label]) => (
            <label key={k}>
              {label}
              <select
                disabled={disabled}
                value={edit[k]}
                onChange={(e) => update({ [k]: e.target.value })}
              >
                {Object.entries(list).map(([v, name]) => (
                  <option key={v} value={v}>
                    {name}
                  </option>
                ))}
              </select>
            </label>
          ))}
        </div>
        <label className="lostCheck">
          <input
            type="checkbox"
            disabled={disabled}
            checked={edit.possession_lost}
            onChange={(e) => update({ possession_lost: e.target.checked })}
          />
          Possession lost
        </label>
      </div>
      <div>
        <Pitch events={events} event={edit} update={update} disabled={disabled} />
        <div className="actions">
          {event.verdict !== "pending" && (
            <button disabled={disabled} onClick={() => save(edit, "pending")}>
              Reopen
            </button>
          )}
          <button disabled={disabled} onClick={() => save(edit, "excluded")}>
            Exclude
          </button>
          <button className="lime" disabled={disabled} onClick={() => save(edit, "confirmed")}>
            <Icon name="tick" />
            Confirm
          </button>
        </div>
      </div>
    </div>
  );
}

export default function PlayerStats({ game, path, player, close }) {
  const scope = "/g/" + game.key + "/" + player.id;
  const [report, setReport] = useState(null);
  const [verified, setVerified] = useState(false);
  const [saving, setSaving] = useState(false);
  const [at, select] = useState(0);
  const [error, setError] = useState("");
  useEffect(() => {
    const controller = new AbortController();
    api(scope + "/stats", null, { signal: controller.signal })
      .then(setReport)
      .catch((e) => {
        if (!controller.signal.aborted) setError(e.message);
      });
    return () => controller.abort();
  }, [scope]);
  async function save(edit, verdict) {
    setSaving(true);
    setError("");
    try {
      const { time_us, revision, action, body_part, duel, possession_lost, pitch_x, pitch_y } =
        edit;
      const next = await api(scope + "/stats", {
        time_us,
        revision,
        action,
        body_part,
        duel,
        possession_lost,
        pitch_x,
        pitch_y,
        verdict,
      });
      setReport(next);
      const i = next.events.findIndex((e, n) => n > at && e.verdict === "pending");
      if (i >= 0 && verdict !== "pending") select(i);
    } catch (e) {
      setError(e.message);
    } finally {
      setSaving(false);
    }
  }
  const event = report?.events[at];
  const counts = verified ? report?.totals : report?.estimates;
  return (
    <Dialog id="statDialog" aria-labelledby="statTitle" onClose={close} locked={saving}>
      <div className="titleLine">
        <h2 id="statTitle">
          {player.number && "#" + player.number + " "}
          {player.name} · Match stats
        </h2>
        <button
          type="button"
          className="icon"
          aria-label="Close stats"
          onClick={close}
          disabled={saving}
        >
          <Icon name="x" />
        </button>
      </div>
      {error && <p role="alert">{error}</p>}
      {report && (
        <>
          <div className="statSwitch">
            <button type="button" aria-pressed={!verified} onClick={() => setVerified(false)}>
              With estimates
            </button>
            <button type="button" aria-pressed={verified} onClick={() => setVerified(true)}>
              Confirmed only
            </button>
          </div>
          <Totals totals={counts} seen={report.tracking?.seconds} />
          <p>
            {verified
              ? "Only confirmed events count here."
              : "Estimates include unverified touches."}{" "}
            {counts.passes
              ? "Accuracy is based on " +
                counts.passes +
                (counts.passes === 1 ? " pass." : " passes.")
              : "No passes identified yet."}{" "}
            Check each play and add contact type and location. Excluding an event leaves highlights
            unchanged. <Link href={playerUrl(path, player.id)}>Mark a missing touch ↗</Link>
          </p>
          {game.busy && <p>Wait for processing to finish before changing events.</p>}
          {event ? (
            <>
              <div className="statList" aria-label="Detected moments">
                {report.events.map((e, i) => (
                  <button
                    key={e.time_us}
                    className={e.verdict}
                    disabled={saving}
                    onClick={() => select(i)}
                    aria-pressed={i === at}
                    title={e.verdict + " · " + actions[e.action]}
                  >
                    {e.verdict === "confirmed" ? "✓ " : e.verdict === "excluded" ? "× " : ""}
                    {stamp(e.time_us / 1e6)}
                  </button>
                ))}
              </div>
              <EventReview
                key={event.time_us + "-" + event.revision}
                {...{ event, scope, save }}
                events={report.events}
                disabled={game.busy || saving}
                duration={game.duration}
              />
            </>
          ) : (
            <div className="blank">No touch candidates yet. Mark one in the player editor.</div>
          )}
        </>
      )}
      {!report && !error && <p>Loading events…</p>}
    </Dialog>
  );
}

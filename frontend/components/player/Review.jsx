import { Icon } from "../Icons";
import { Photo } from "../Shell";
import { stamp } from "../../lib/football";
import { useHold, precise, lengthText } from "../../lib/cuts";
import { clipKind, kindOf, kinds, scoredIn, shownCameras } from "../../lib/reviewClips.mjs";
import { CameraChoices } from "./CameraViews";

const labels = { all: "All", review: "To review", keep: "Included", skip: "Skipped" };
// Whether a clip belongs under one of the type filters.
export const ofKind = (clip, kind, goals) =>
  !kind ||
  (kind === "goal" && scoredIn(clip, goals)) ||
  clip.touches.some((e) => kindOf(e) === kind);
const plurals = {
  goal: "Goals",
  assist: "Assists",
  shot: "Shots",
  tackle: "Tackles",
  interception: "Interceptions",
  recovery: "Recoveries",
  pass_complete: "Completed passes",
  pass_missed: "Missed passes",
};

function Kind({ event: e }) {
  const kind = kindOf(e);
  if (!kind) return null;
  const [name, icon] = kinds[kind];
  return (
    <em className={"kind " + kind} title={"Confirmed as " + name.toLowerCase()}>
      <Icon name={icon} />
      {name}
    </em>
  );
}

function TouchRow({ event: e, grouped, play, choose, post, busy, open, showAngles }) {
  const included = e.status === "keep";
  return (
    <div className={"line touchRow " + e.status}>
      {grouped ? (
        <button
          className="touchTime"
          onClick={() => play(e, true)}
          title={"Edit the cut for " + stamp(e.t)}
          aria-label={"Edit touch at " + stamp(e.t) + " · " + labels[e.status]}
        >
          <time>{stamp(e.t)}</time>
          <span>{labels[e.status]}</span>
          <Kind event={e} />
        </button>
      ) : (
        <span>
          {labels[e.status]}
          <Kind event={e} />
        </span>
      )}
      {e.angles?.length > 0 && (
        <button
          className={grouped ? "icon" : "angleLink"}
          title={"Play this touch beside " + e.angles.map((a) => a.label).join(", ")}
          onClick={() => showAngles(e)}
        >
          <Icon name="film" />
          {!grouped && e.angles.length + 1 + " angles"}
        </button>
      )}
      {e.seed && (
        <button
          className="icon"
          disabled={busy}
          title={"Check reference at " + stamp(e.seed.t)}
          onClick={() => choose(e.seed)}
        >
          <Icon name="shirt" />
        </button>
      )}
      <button
        className="icon yes"
        aria-pressed={included}
        disabled={busy}
        title={included ? "Remove from reel" : "Include in reel"}
        onClick={() => post("review", { t: e.t, status: included ? "skip" : "keep" })}
      >
        <Icon name="tick" />
      </button>
      <button
        className="icon no"
        disabled={busy}
        title={"Delete touch at " + stamp(e.t)}
        onClick={() => post("delete-touch", { t: e.t })}
      >
        <Icon name="cross" />
      </button>
    </div>
  );
}

function Card({ clip, current, scope, download, camera, toggleCamera, ...props }) {
  const { t, cut, touches } = clip;
  const grouped = touches.length > 1;
  const playable = grouped ? clip : touches[0];
  const status = touches.every((e) => e.status === touches[0].status) ? touches[0].status : "mixed";
  const active = touches.some((e) => e.t === current);
  const cameras = new Set(touches.flatMap((e) => (e.angles || []).map((a) => a.label))).size;
  const scored = scoredIn(clip, props.data.goals);
  const kind = clipKind(clip, scored);
  const handlers = useHold(
    () => props.play(playable, false),
    grouped ? undefined : () => props.play(playable, true),
  );
  return (
    <article className={"card " + status + (active ? " current" : "")} data-t={t}>
      {kind && (
        <span className={"cardKind " + kind} aria-hidden="true">
          <Icon name={kinds[kind][1]} />
        </span>
      )}
      <button
        {...handlers}
        className={"preview" + (touches.some((e) => e.cut) ? " edited" : "")}
        title={
          "Play " +
          precise(cut[0]) +
          " – " +
          precise(cut[1]) +
          (grouped ? " · Click a touch time below to edit its cut" : " · Hold to edit")
        }
      >
        <Icon name="playIcon" />
        <Photo src={scope + "/event/" + t} alt={"Touch at " + stamp(t)} />
        <time>{stamp(t)}</time>
        {grouped && (
          <span className="cardBadges">
            <b>{touches.length} touches</b>
            {cameras > 0 && <b>{cameras + 1} angles</b>}
          </span>
        )}
        <span className="cardLength">{lengthText(cut)}</span>
      </button>
      <button
        className="clipShortcut"
        title={"Download clip at " + stamp(t)}
        onClick={() => download(playable)}
      >
        <Icon name="download" />
      </button>
      {scored && (
        <b className="goalBadge" title="The match analysis found a goal in this clip">
          <Icon name="goal" />
          Goal
        </b>
      )}
      <CameraChoices
        compact
        clip={clip}
        duration={props.data.duration}
        shown={active ? shownCameras(camera) : undefined}
        onToggle={(angle) => toggleCamera(playable, angle)}
      />
      {touches.map((event) => (
        <TouchRow key={event.t} event={event} grouped={grouped} {...props} />
      ))}
    </article>
  );
}

export default function Review({
  clips,
  visible,
  filter,
  setFilter,
  kind,
  setKind,
  deleted = [],
  dismiss,
  ...props
}) {
  const { player, video, busy, post, data } = props;
  const events = player?.events || [];
  const scanning = player && data.scanning_player === player.id;
  const waiting = data.needs_touch_search && data.busy && !scanning;
  const stopped = player?.touch_scan === "started" && !scanning;
  const searched = player?.touch_scan === "complete" || player?.sightings?.length > 0;
  const total = player?.sightings?.length || 0;
  const checked = player?.sightings?.filter((s) => s.checked).length || 0;
  function mark() {
    video.current.pause();
    post("mark", { t: video.current.currentTime });
  }
  return (
    <>
      <div className="line reviewHead">
        <h2>
          Touch review{" "}
          <small id="totalEvents" title={events.length + " touches"}>
            {clips.length} {clips.length === 1 ? "clip" : "clips"}
          </small>
        </h2>
        <div id="filters">
          {Object.entries(labels).map(([status, label]) => (
            <button
              key={status}
              data-status={status}
              className={status === filter ? "active" : ""}
              onClick={() => setFilter(status)}
            >
              {label}
            </button>
          ))}
          {Object.keys(kinds).map((key) => {
            const found = clips.filter((clip) => ofKind(clip, key, data.goals)).length;
            // Goals is always offered. Other types appear once a touch is confirmed as one.
            if (!found && key !== "goal" && key !== kind) return null;
            return (
              <button
                key={key}
                data-kind={key}
                className={"kindFilter" + (key === kind ? " active" : "")}
                aria-pressed={key === kind}
                disabled={!found && key !== kind}
                title={
                  key === "goal"
                    ? found
                      ? "Clips with a goal the match analysis found, for either team"
                      : "No clip of this player is next to a goal the match analysis found"
                    : "Clips with a touch confirmed as this type"
                }
                onClick={() => setKind(key === kind ? "" : key)}
              >
                <Icon name={kinds[key][1]} />
                {plurals[key]} <small>{found}</small>
              </button>
            );
          })}
        </div>
        {data.angles_pending > 0 && (
          <button
            id="linkAngles"
            disabled={busy}
            title={
              "Check " +
              data.angle_cameras +
              (data.angle_cameras === 1 ? " other camera" : " other cameras") +
              " for a close view of each touch"
            }
            onClick={() => post("link-angles")}
          >
            <Icon name="film" />
            Find other angles
          </button>
        )}
        <button id="mark" disabled={busy || !player} onClick={mark}>
          <Icon name="bookmark" />
          Mark touch
        </button>
      </div>
      {(scanning || waiting) && (
        <div id="touchProgress" role="status">
          <div className="line">
            <Icon name="search" />
            <strong>Finding touches for {player.name}</strong>
            <span>{waiting ? "Waiting for the current job to finish" : data.message}</span>
          </div>
          <progress
            aria-label="Sightings checked"
            max={total || 1}
            value={scanning && total ? checked : undefined}
          />
        </div>
      )}
      {deleted.length > 0 && (
        <div id="undoDelete" className="line" role="status">
          <span>
            {deleted.length === 1
              ? "Deleted touch at " + stamp(deleted[0])
              : deleted.length + " touches deleted · last at " + stamp(deleted.at(-1))}
          </span>
          <button disabled={busy} onClick={() => post("restore-touch", { t: deleted.at(-1) })}>
            Undo
          </button>
          <button className="icon" aria-label="Dismiss" title="Dismiss" onClick={dismiss}>
            <Icon name="cross" />
          </button>
        </div>
      )}
      <div id="review">
        {visible.map((clip) => (
          <Card key={clip.t} clip={clip} {...props} />
        ))}
        {!visible.length && !scanning && !waiting && (
          <div className="empty">
            {events.length
              ? "No touches in this view."
              : stopped
                ? "The search stopped. Choose Scan full match to continue."
                : searched
                  ? "No touches to review. Add another view and scan again, or use Mark touch."
                  : !player?.profile.views.length
                    ? "Save a player view to find possible touches, or use Mark touch."
                    : "Choose Scan full match to find possible touches, or use Mark touch."}
          </div>
        )}
      </div>
    </>
  );
}

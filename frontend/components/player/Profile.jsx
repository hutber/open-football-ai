import { useState } from "react";
import { stamp } from "../../lib/football";
import { Dialog, Photo } from "../Shell";
import { Icon } from "../Icons";

function View({ base, view }) {
  return <Photo src={base + view.id} alt={view.angle + " view at " + stamp(view.t)} />;
}
function Gallery({ base, player, data, pending, choose, busy, post, error, close }) {
  const { views } = player.profile;
  const numbered = views.some((v) => v.numbered);
  const [number, setNumber] = useState(player.profile.number || "");
  const [position, setPosition] = useState(player.profile.position || "");
  const [angle, setAngle] = useState(numbered ? "front" : "back");
  async function save(e) {
    e.preventDefault();
    const capture = e.nativeEvent.submitter.id === "saveView";
    if (
      await (capture
        ? post("save-view", { ...pending, number, angle, position })
        : post("save-number", { number, position }))
    )
      close();
  }
  return (
    <Dialog id="profileDialog" aria-labelledby="profileTitle" onClose={close}>
      <div className="line">
        <h2 id="profileTitle">{player.name} · Player profile</h2>
        <button className="icon" id="profileClose" aria-label="Close profile" onClick={close}>
          <Icon name="cross" />
        </button>
      </div>
      <form onSubmit={save}>
        <div className="line profileNumber">
          <label htmlFor="shirtNumber">Shirt number</label>
          <input
            id="shirtNumber"
            inputMode="numeric"
            pattern="[0-9]{0,3}"
            maxLength={3}
            placeholder="18"
            value={number}
            onChange={(e) => setNumber(e.target.value)}
          />
          <button id="saveNumber" disabled={busy}>
            {player.profile.variant ? "Save details" : "Save number"}
          </button>
        </div>
        {player.profile.variant && (
          <div className="line profileNumber">
            <label htmlFor="playerPosition">Position</label>
            <input
              id="playerPosition"
              value={position}
              placeholder="CB, CF…"
              pattern="[a-zA-Z]{0,5}"
              maxLength={5}
              onChange={(e) => setPosition(e.target.value.toUpperCase())}
            />
          </div>
        )}
        <p id="profileNote">
          {player.profile.variant
            ? "This number is shared. Scans use clear sightings of this player and your saved views. Check the head and kit before adding a view."
            : numbered
              ? "Back views supply the number pattern. Front and side views help when the number is hidden."
              : "Save a clear back view with the number visible, then add a front and a side view."}
          {!pending && " Turn on Select player and click a shirt in the match camera to add a view."}
        </p>
        {pending && (
          <div className="line captureView" id="captureView">
            <label htmlFor="viewAngle" id="viewTime">
              Selected · {stamp(pending.t)}
            </label>
            <select
              id="viewAngle"
              aria-label="Player angle"
              value={angle}
              onChange={(e) => setAngle(e.target.value)}
            >
              <option value="back">Back</option>
              <option value="front">Front</option>
              <option value="side">Side</option>
            </select>
            <button className="lime" id="saveView" disabled={busy}>
              Save view
            </button>
          </div>
        )}
      </form>
      {!!views.length && (
        <div id="profileGallery">
          {views.map((v) => {
            const label = v.angle[0].toUpperCase() + v.angle.slice(1);
            return (
              <div key={v.id} className="profileTile">
                <button
                  className="viewPhoto"
                  title={"Go to " + stamp(v.t)}
                  onClick={() => {
                    close();
                    choose({ t: v.t, x: v.x, y: v.y });
                  }}
                >
                  <View base={base} view={v} />
                  <b>{label}</b>
                  <time>{stamp(v.t)}</time>
                </button>
                <button
                  className="shirtAction remove"
                  title={"Remove " + label + " at " + stamp(v.t)}
                  disabled={busy}
                  onClick={() => post("remove-view", { view: v.id })}
                >
                  <Icon name="cross" />
                </button>
              </div>
            );
          })}
        </div>
      )}
      <p id="profileLocation">
        Views are saved beside this recording in Touchline / {data.filename}.
      </p>
      <p id="profileError" role="alert">
        {error}
      </p>
    </Dialog>
  );
}
export default function Profile({ scan, ...props }) {
  const { player, scope, pending, busy, video } = props;
  const [show, setShow] = useState(false);
  const { views, number } = player.profile;
  const base = scope + "/profile/" + player.id + "/";
  const stack = ["front", "side", "back"]
    .map((a) => views.find((v) => v.angle === a))
    .filter(Boolean);
  return (
    <>
      <div id="profileBar">
        <button
          id="openProfile"
          title="Open player profile"
          disabled={busy}
          onClick={() => {
            video.current.pause();
            setShow(true);
          }}
        >
          <span id="viewStack">
            {stack.length ? (
              stack.map((view) => <View key={view.id} base={base} view={view} />)
            ) : (
              <Icon name="shirt" />
            )}
          </span>
          <span id="profileLabel">
            {pending
              ? "+ Add view"
              : (number ? "#" + number + " · " : "") +
                (views.length
                  ? views.length + (views.length === 1 ? " view" : " views")
                  : "Player profile")}
          </span>
          <Icon name="right" />
        </button>
        <button
          className="secondary"
          id="scanMatch"
          disabled={busy || !views.length || !!props.data.scan_warning}
          title={
            props.data.scan_warning ||
            (views.length
              ? "Search the recording using every saved view"
              : "Save a player view first")
          }
          onClick={scan}
        >
          Scan full match
        </button>
      </div>
      {show && <Gallery {...props} base={base} close={() => setShow(false)} />}
    </>
  );
}

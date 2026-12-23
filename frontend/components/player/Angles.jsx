import { useRef } from "react";
import { Icon } from "../Icons";
import { Dialog } from "../Shell";
import { stamp } from "../../lib/football";
import { cutOf, lengthText } from "../../lib/cuts";

// One touch seen from every camera that caught it up close.
export default function Angles({ event, data, scope, busy, post, close }) {
  const grid = useRef(null);
  const cut = cutOf(event, data.duration);
  const base = scope + "/angle/" + event.t + "/";
  function replay() {
    for (const video of grid.current.querySelectorAll("video")) {
      video.currentTime = video.dataset.start || 0;
      video.play().catch(() => {});
    }
  }
  return (
    <Dialog id="anglesDialog" aria-labelledby="anglesTitle" onClose={close}>
      <div className="line">
        <h2 id="anglesTitle">
          Camera angles <small>{stamp(event.t)}</small>
        </h2>
        <button className="icon" type="button" aria-label="Close" onClick={close}>
          <Icon name="cross" />
        </button>
      </div>
      <div className="angleGrid" ref={grid}>
        <figure>
          <video
            src={scope + "/media#t=" + cut[0] + "," + cut[1]}
            data-start={cut[0]}
            poster={scope + "/event/" + event.t}
            controls
            muted
            playsInline
            preload="none"
          />
          <figcaption>
            <strong>Match camera</strong>
            <span>{lengthText(cut)}</span>
          </figcaption>
        </figure>
        {event.angles.map((angle, index) => (
          <figure key={angle.file}>
            <video
              src={base + index + ".mp4"}
              poster={base + index + ".jpg"}
              controls
              muted
              loop
              playsInline
              preload="none"
            />
            <figcaption>
              <strong title={angle.file}>{angle.label}</strong>
              <label title="Play this angle after the touch in the exported reel">
                <input
                  type="checkbox"
                  checked={angle.reel !== false}
                  disabled={busy}
                  onChange={(e) => post("angle", { t: event.t, index, reel: e.target.checked })}
                />{" "}
                In reel
              </label>
            </figcaption>
          </figure>
        ))}
      </div>
      <div className="actions">
        <button type="button" onClick={close}>
          Close
        </button>
        <button type="button" className="lime" onClick={replay}>
          <Icon name="playIcon" />
          Play all
        </button>
      </div>
    </Dialog>
  );
}

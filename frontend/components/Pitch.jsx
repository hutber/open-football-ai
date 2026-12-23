import { useEffect, useRef, useState } from "react";
import { Icon } from "./Icons";
import { api } from "../lib/football";
import { FORMATIONS, arrange, place, slots } from "../lib/lineup.mjs";

// The team on a pitch. Drag players from the bench or between places; the formation sets the
// places they snap to. Our goal is on the left.
export default function Pitch({ game, base, setGame, setError }) {
  const saved = game.lineup || { formation: FORMATIONS[0], spots: {} };
  const [lineup, setLineup] = useState(saved);
  const [drag, setDrag] = useState(null);
  const field = useRef(null);
  const sent = useRef(0);
  const key = JSON.stringify(saved);
  // Another tab or a removed player changes the saved line-up underneath this one.
  useEffect(() => setLineup(JSON.parse(key)), [key]);

  async function save(next) {
    setLineup(next);
    setError("");
    const turn = ++sent.current;
    try {
      const fresh = await api(base + "/formation", next);
      if (turn === sent.current) setGame(fresh);
    } catch (err) {
      if (turn === sent.current) setLineup(saved);
      setError(err.message);
    }
  }
  function pointOn(e) {
    const box = field.current.getBoundingClientRect();
    const x = (e.clientX - box.left) / box.width;
    const y = (e.clientY - box.top) / box.height;
    return x < 0 || x > 1 || y < 0 || y > 1 ? null : [x, y];
  }
  function grab(e, id) {
    if (e.button) return;
    e.preventDefault();
    e.currentTarget.setPointerCapture(e.pointerId);
    setDrag({ id, x: e.clientX, y: e.clientY });
  }
  const move = (e) => drag && setDrag({ ...drag, x: e.clientX, y: e.clientY });
  function drop(e) {
    if (!drag) return;
    setDrag(null);
    const next = place(lineup.spots, drag.id, pointOn(e), lineup.formation);
    if (JSON.stringify(next) !== JSON.stringify(lineup.spots)) save({ ...lineup, spots: next });
  }
  const handlers = (id) => ({
    onPointerDown: (e) => grab(e, id),
    onPointerMove: move,
    onPointerUp: drop,
    onPointerCancel: () => setDrag(null),
  });
  const token = (p) => (
    <>
      <span className="pitchFace">
        {p.photo ? (
          <img src={base + "/profile/" + p.id + "/" + p.photo} alt="" draggable={false} />
        ) : (
          <Icon name="shirt" />
        )}
        {p.number && <b>{p.number}</b>}
      </span>
      <strong>{p.name}</strong>
    </>
  );
  const on = game.players.filter((p) => lineup.spots[p.id]);
  const bench = game.players.filter((p) => !lineup.spots[p.id]);
  const held = drag && game.players.find((p) => p.id === drag.id);
  const full = on.length >= 11;
  return (
    <section id="lineup">
      <div className="titleLine">
        <h2>
          Line-up <small>{on.length} / 11</small>
        </h2>
        <div className="actions">
          <label>
            Formation
            <select
              value={lineup.formation}
              onChange={(e) =>
                save({ formation: e.target.value, spots: arrange(lineup.spots, e.target.value) })
              }
            >
              {FORMATIONS.map((f) => (
                <option key={f}>{f}</option>
              ))}
            </select>
          </label>
          <button
            type="button"
            disabled={!on.length}
            onClick={() => save({ ...lineup, spots: {} })}
          >
            Clear
          </button>
        </div>
      </div>
      <div className="pitchLayout">
        <div className="pitchField" ref={field}>
          <i className="halfway" />
          <i className="circle" />
          <i className="box ours" />
          <i className="box theirs" />
          <i className="six ours" />
          <i className="six theirs" />
          {slots(lineup.formation).map(([x, y]) => (
            <i
              key={x + "," + y}
              className="pitchSlot"
              style={{ left: x * 100 + "%", top: y * 100 + "%" }}
            />
          ))}
          {on.map((p) => (
            <button
              type="button"
              key={p.id}
              className={"pitchPlayer" + (drag?.id === p.id ? " lifted" : "")}
              style={{
                left: lineup.spots[p.id][0] * 100 + "%",
                top: lineup.spots[p.id][1] * 100 + "%",
              }}
              title={"Drag " + p.name + " to another place, or off the pitch to the bench"}
              {...handlers(p.id)}
            >
              {token(p)}
            </button>
          ))}
          <span className="pitchWay">Attacking →</span>
        </div>
        <div className="pitchBench">
          <h3>Bench</h3>
          {bench.map((p) => (
            <button
              type="button"
              key={p.id}
              className={"pitchPlayer" + (drag?.id === p.id ? " lifted" : "")}
              disabled={full}
              title={full ? "Eleven players are already on the pitch" : "Drag " + p.name + " onto the pitch"}
              {...handlers(p.id)}
            >
              {token(p)}
            </button>
          ))}
          {!bench.length && (
            <p>{game.players.length ? "Everyone is on the pitch." : "Add players to place them."}</p>
          )}
        </div>
      </div>
      {held && (
        <div className="pitchPlayer pitchGhost" style={{ left: drag.x, top: drag.y }}>
          {token(held)}
        </div>
      )}
    </section>
  );
}

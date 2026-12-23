import { useState } from "react";
import { Icon } from "./Icons";
import { api, stamp } from "../lib/football";

// Every goal moment of the match. The analysis finds when; a person says who.
export default function Goals({ game, base, setGame, setError, watch }) {
  const [saving, setSaving] = useState(null);
  const [when, setWhen] = useState("");
  const goals = game.goals || [];
  if (!goals.length && !game.match?.summary) return null;
  const squad = game.players;
  const named = goals.filter((g) => g.scorer).length;
  const seconds = /^\d+(:[0-5]?\d){1,2}$/.test(when.trim())
    ? when
        .trim()
        .split(":")
        .reduce((a, b) => a * 60 + Number(b), 0)
    : null;
  async function save(goal, change) {
    setSaving(goal.t);
    setError("");
    try {
      const body = { t: goal.t, scorer: goal.scorer || "", assist: goal.assist || "", ...change };
      // Nobody assists an opposition goal, and a scorer cannot set up their own.
      if (body.scorer === "opposition" || body.scorer === body.assist) body.assist = "";
      setGame(await api(base + "/goal", body));
    } catch (err) {
      setError(err.message);
    } finally {
      setSaving(null);
    }
  }
  return (
    <section id="goals" className="panel">
      <div className="titleLine">
        <h2>
          Goals <small>{goals.length}</small>
        </h2>
        <p>
          {named} of {goals.length} named. A named goal counts as confirmed for that player.
        </p>
      </div>
      <ol>
        {goals.map((goal, i) => {
          const from = goal.span ? goal.span[0] : Math.max(0, goal.t - 10);
          return (
            <li key={goal.t} className={goal.scorer ? "named" : ""}>
              <button
                type="button"
                className="goalTime"
                title={
                  goal.source === "added by hand"
                    ? "Added by hand. Watch from ten seconds before."
                    : goal.span
                      ? "The saved goal clip puts this goal between " +
                        stamp(goal.span[0]) +
                        " and " +
                        stamp(goal.span[1]) +
                        ". Watch from there."
                      : "Found from the kick-off that followed. Watch the minute before it."
                }
                onClick={() => watch(goal.about ? Math.max(0, goal.t - 30) : from)}
              >
                <Icon name="playIcon" />
                <b>{i + 1}</b>
                {goal.span
                  ? stamp(goal.span[0]) + " – " + stamp(goal.span[1])
                  : (goal.about ? "about " : "") + stamp(goal.t)}
                {goal.source === "added by hand" && (
                  <small
                    role="button"
                    tabIndex={0}
                    title="Remove this goal, which was added by hand"
                    onClick={(e) => {
                      e.stopPropagation();
                      save(goal, { remove: true });
                    }}
                  >
                    Remove
                  </small>
                )}
              </button>
              <label>
                Scorer
                <select
                  value={goal.scorer || ""}
                  disabled={saving !== null || game.busy}
                  onChange={(e) => save(goal, { scorer: e.target.value })}
                >
                  <option value="">Not named</option>
                  {squad.map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.name}
                      {p.number ? " · " + p.number : ""}
                    </option>
                  ))}
                  <option value="other">Another teammate</option>
                  <option value="opposition">Opposition</option>
                </select>
              </label>
              <label>
                Assist
                <select
                  value={goal.assist || ""}
                  disabled={
                    saving !== null || game.busy || !goal.scorer || goal.scorer === "opposition"
                  }
                  onChange={(e) => save(goal, { assist: e.target.value })}
                >
                  <option value="">None named</option>
                  {squad
                    .filter((p) => p.id !== goal.scorer)
                    .map((p) => (
                      <option key={p.id} value={p.id}>
                        {p.name}
                        {p.number ? " · " + p.number : ""}
                      </option>
                    ))}
                  <option value="other">Another teammate</option>
                </select>
              </label>
              {!goal.scorer && goal.touches?.length > 0 && (
                <div className="goalTouches">
                  <span>Touches seen around the goal. Watch one, then name the scorer.</span>
                  {goal.touches.map((touch) => {
                    const player = squad.find((p) => p.id === touch.who);
                    const team = ["Purple", "Red"][touch.kit];
                    const shirt = touch.who.startsWith(team + " ")
                      ? touch.who.slice(team.length + 1)
                      : null;
                    return (
                      <span className="goalTouch" key={touch.t}>
                        <button
                          type="button"
                          title="Watch from four seconds before this touch"
                          onClick={() => watch(Math.max(0, touch.t - 4))}
                        >
                          {stamp(touch.t)} ·{" "}
                          {player ? player.name : shirt ? team + " No. " + shirt : team}
                          {touch.part === "upper" ? " · head or chest" : ""}
                        </button>
                        {player && (
                          <button
                            type="button"
                            className="lime"
                            disabled={saving !== null || game.busy}
                            onClick={() => save(goal, { scorer: player.id })}
                          >
                            Scorer
                          </button>
                        )}
                      </span>
                    );
                  })}
                </div>
              )}
            </li>
          );
        })}
      </ol>
      <form
        className="addGoal"
        onSubmit={(e) => {
          e.preventDefault();
          if (seconds !== null) save({ t: seconds }, { add: true }).then(() => setWhen(""));
        }}
      >
        <label>
          A goal that is not listed
          <input
            value={when}
            onChange={(e) => setWhen(e.target.value)}
            placeholder="0:35:40"
            aria-label="Match time of the goal"
            inputMode="numeric"
          />
        </label>
        <button type="submit" disabled={seconds === null || saving !== null || game.busy}>
          Add goal
        </button>
      </form>
    </section>
  );
}

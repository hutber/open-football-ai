import { useEffect, useState } from "react";
import Link from "next/link";
import { amount, api, folderUrl, highlightsUrl, queryFor } from "../lib/football";
import { Icon } from "./Icons";
import { Dialog } from "./Shell";
import { cleanEdit, useClipJob } from "./ClipJob";

const editions = [
  ["general", "General highlights", "Goals and other plays you keep"],
  ["goals", "Goals only", "Confirmed goals and their replays"],
  ["both", "Both", "Create both videos. Identical edits are saved once."],
];

function ScoreEdit({ current, videos, close, submit }) {
  const edits = videos.filter((v) => v.clip_actions && cleanEdit(v));
  const other = videos.filter((v) => v.clip_actions && !cleanEdit(v));
  const preferred = edits.find((v) => v.name.startsWith(current.name + " - ")) || edits[0];
  const [path, setPath] = useState(preferred?.path || current.path);
  const selected = videos.find((v) => v.path === path);
  return (
    <Dialog id="scoreEdit" onClose={close} aria-labelledby="scoreEditTitle">
      <h2 id="scoreEditTitle">Add score/time</h2>
      <p>
        Choose an existing highlights video from this folder. The scored copy will be saved separately.
      </p>
      <label>
        Highlights video
        <select value={path} onChange={(e) => setPath(e.target.value)}>
          {[...edits, ...other].map((v) => (
            <option key={v.path} value={v.path}>
              {v.name}
            </option>
          ))}
        </select>
      </label>
      <p>
        {selected?.breakdown
          ? "The saved goal times will be reused."
          : "Check or enter the goal times in the Football Clips window."}
      </p>
      <div className="actions">
        <button onClick={close}>Cancel</button>
        <button className="lime" disabled={!selected} onClick={() => submit(path)}>
          Continue
        </button>
      </div>
    </Dialog>
  );
}

export function GameClips({ path, revision, refresh }) {
  const folder = path.split("/").slice(0, -1).join("/");
  const [data, setData] = useState(null);
  const [error, setError] = useState("");
  const [source, setSource] = useState("file-highlights");
  const [edition, setEdition] = useState("both");
  const [scoreTime, setScoreTime] = useState(true);
  const [choosing, setChoosing] = useState(false);
  const { busy, run, status } = useClipJob(folder, data?.clip_job, refresh);
  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    api("/api/folder?" + queryFor(folder), null, { signal }).then(
      (listing) => {
        if (signal.aborted) return;
        setData(listing);
        setError("");
      },
      (err) => {
        if (!signal.aborted) setError(err.message);
      },
    );
    return () => controller.abort();
  }, [folder, revision]);

  const current = data?.videos.find((v) => v.path === path);
  const tools = data?.clip_tools || {};
  const file = source === "file-highlights";
  const saved = source === "clips-highlights";
  const unavailable = busy || (file ? !current?.clip_actions : saved ? !tools.path : !tools.recordings);
  function highlights() {
    run(source + (scoreTime ? "" : "-plain"), file ? path : folder, edition);
  }
  function score(target) {
    setChoosing(false);
    run("file-score", target);
  }

  return (
    <div className="gameClips" role="group" aria-label="Football clips">
      <div className="clipTools gameClipBar">
        <div className="clipTools">
          <button
            disabled={busy || !current?.clip_actions}
            onClick={() => run("file-goals", path)}
            title="Save individual goals from this video"
          >
            <Icon name="scissors" />
            Generate goal clips
          </button>
          {tools.recordings && (
            <button
              disabled={busy}
              onClick={() => run("match")}
              title="Group camera angles for each goal across this folder"
            >
              <Icon name="pitch" />
              Group all goals in folder
            </button>
          )}
        </div>
        <div className="clipTools gameHighlights" role="group" aria-label="Create highlights">
          <label className="highlightSource">
            From
            <select
              aria-label="Highlights source"
              value={source}
              disabled={busy}
              onChange={(e) => setSource(e.target.value)}
            >
              <option value="file-highlights" disabled={!current?.clip_actions}>
                This video
              </option>
              {tools.path && (
                <option value="clips-highlights">
                  {tools.loose ? amount(tools.loose, "saved clip") : "Grouped goals"}
                </option>
              )}
              {tools.recordings && <option value="highlights">Folder recordings</option>}
            </select>
          </label>
          <div className="highlightEditions" role="radiogroup" aria-label="Highlights type">
            {editions.map(([value, label, hint]) => (
              <label key={value} title={hint}>
                <input
                  type="radio"
                  name="highlights-edition"
                  value={value}
                  checked={edition === value}
                  disabled={busy}
                  onChange={() => setEdition(value)}
                />
                <span>{label}</span>
              </label>
            ))}
          </div>
          <label className="highlightGraphics" title="Show the score and time on the new highlights">
            <input
              type="checkbox"
              checked={scoreTime}
              disabled={busy}
              onChange={(e) => setScoreTime(e.target.checked)}
            />
            Score/time
          </label>
          <button className="lime" disabled={unavailable} onClick={highlights}>
            <Icon name="film" />
            Create highlights
          </button>
        </div>
        <button
          disabled={busy || !current?.clip_actions}
          title="Add a scoreboard to an existing highlights video"
          onClick={() => (cleanEdit(current) ? score(path) : setChoosing(true))}
        >
          <Icon name="plus" />
          Add score/time
        </button>
      </div>
      {error && <p role="alert">{error}</p>}
      {current && !current.clip_actions && <p>Football Clips cannot export this video format.</p>}
      {current?.goals_path && (
        <Link className="savedClips" href={folderUrl(current.goals_path)}>
          <Icon name="folder" />
          View {amount(current.goal_count, "goal clip")} from this video
        </Link>
      )}
      {(current?.edit || tools.edit) && (
        <Link className="savedClips" href={highlightsUrl(current?.edit || tools.edit)}>
          <Icon name="scissors" />
          Fine-tune the highlights {current?.edit ? "from this video" : "from this folder"}
        </Link>
      )}
      {status}
      {choosing && current && (
        <ScoreEdit
          current={current}
          videos={data.videos}
          close={() => setChoosing(false)}
          submit={score}
        />
      )}
    </div>
  );
}

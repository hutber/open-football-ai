import { useCallback, useEffect, useState, useRef } from "react";
import { useRouter } from "next/router";
import Link from "next/link";
import { Icon } from "../components/Icons";
import { GameClips } from "../components/GameClips";
import { RemovePlayer, RemovedPlayers } from "../components/Roster";
import { ProcessPlayers, PlayerResults } from "../components/ProcessPlayers";
import PlayerStats from "../components/PlayerStats";
import Goals from "../components/Goals";
import TeamStats from "../components/TeamStats";
import Pitch from "../components/Pitch";
import { Dialog, LibraryShell, Photo } from "../components/Shell";
import Video from "../components/player/Video";
import {
  api,
  amount,
  gameApi,
  gameName,
  gameUrl,
  playerUrl,
  queryFor,
  stamp,
  size,
  eta,
} from "../lib/football";

export default function GamePage() {
  const { isReady, query } = useRouter();
  const path = String(query.path || "");
  return isReady ? <Game key={path} path={path} /> : null;
}

function Game({ path }) {
  const router = useRouter();
  const [game, setGame] = useState(null);
  const [error, setError] = useState("");
  const [selection, select] = useState(undefined);
  const [xi, setXI] = useState(null);
  const [waiting, setWaiting] = useState(null);
  const [revision, reload] = useState(0);
  const [starting, setStarting] = useState(false);
  const [openingNemo, setOpeningNemo] = useState(false);
  const [changingTeam, setChangingTeam] = useState(false);
  const [savingTeam, setSavingTeam] = useState(false);
  const [processing, setProcessing] = useState(false);
  const [report, setReport] = useState(null);
  const [seek, setSeek] = useState(null);
  const base = game && gameApi(game.key);
  useEffect(() => {
    const abort = new AbortController();
    const { signal } = abort;
    let timer;
    async function load() {
      try {
        // Only an explicit file selection starts analysis. Reopening its URL is read-only.
        const start = location.hash === "#analyse" || starting;
        const data = await (start
          ? api("/api/analyse", { path }, { signal })
          : api("/api/game?" + queryFor(path), null, { signal }));
        if (signal.aborted) return;
        if (location.hash === "#analyse")
          router.replace(gameUrl(path), undefined, { shallow: true, scroll: false });
        setGame(data);
        if (data.team && data.team !== "Both") {
          setXI((current) => (current?.kit === data.team ? current : null));
        }
        setError("");
        if (starting) setStarting(false);
        else if (data.busy && !(waiting && data.complete)) timer = setTimeout(load, 1200);
        else if (waiting) {
          if (data.complete) {
            const items = await api(gameApi(data.key) + "/lineup", waiting, { signal });
            if (!signal.aborted) setXI({ ...waiting, items });
          }
          if (!signal.aborted) setWaiting(null);
        }
      } catch (e) {
        if (!signal.aborted) {
          setStarting(false);
          setWaiting(null);
          setError(e.message);
        }
      }
    }
    timer = setTimeout(load, 0);
    return () => {
      clearTimeout(timer);
      abort.abort();
    };
  }, [path, starting, waiting, revision]);
  const refresh = useCallback(() => reload((x) => x + 1), []);
  useEffect(() => {
    if (!game || game.busy || starting || waiting) return;
    window.addEventListener("focus", refresh);
    return () => window.removeEventListener("focus", refresh);
  }, [game, starting, waiting, refresh]);
  async function openInNemo() {
    setOpeningNemo(true);
    setError("");
    try {
      await api(base + "/open-in-nemo", {});
    } catch (e) {
      setError(e.message);
    } finally {
      setOpeningNemo(false);
    }
  }
  async function stop() {
    try {
      await api(base + "/stop", {});
      setWaiting(null);
      refresh();
    } catch (e) {
      setError(e.message);
    }
  }
  function find(request) {
    setWaiting(request);
    if (!game.complete && !game.busy) setStarting(true);
  }
  async function chooseTeam(team) {
    if (savingTeam) return;
    setSavingTeam(true);
    try {
      const next = await api(base + "/team", { team, previous: game.team });
      setGame(next);
      setChangingTeam(false);
      setXI(null);
      setWaiting(null);
      refresh();
    } catch (err) {
      setError(err.message);
    } finally {
      setSavingTeam(false);
    }
  }
  const title = game ? gameName(game.filename) : "Game";
  return (
    <LibraryShell game path={path} title={title} error={error || game?.error} onReload={refresh}>
      {game && (
        <section id="game">
          <div className="heading">
            <div>
              <h1 id="gameTitle">{title}</h1>
              <p className="path" id="gameDetails">
                {[
                  game.filename,
                  game.width + " × " + game.height,
                  game.codec.toUpperCase(),
                  size(game.size),
                ].join(" · ")}
              </p>
            </div>
            <div className="actions gameActions">
              <button
                type="button"
                onClick={openInNemo}
                disabled={openingNemo}
                title="Show the original recording in its folder"
              >
                <Icon name="folder" />
                {openingNemo ? "Opening…" : "Open in Nemo"}
              </button>
              {game.ready && (
                <Link id="editor" className="action" href={playerUrl(path, game.active)}>
                  Open editor <Icon name="arrow" />
                </Link>
              )}
              {game.processing && (
                <button id="processPlayers" className="lime" onClick={() => setProcessing(true)}>
                  <Icon name="playIcon" />
                  Process game
                </button>
              )}
            </div>
          </div>
          <GameClips path={path} revision={revision} refresh={refresh} />
          <div className="gameBody">
            <div className="gameMain">
              <div className="overview">
                <MatchPreview
                  game={game}
                  base={base}
                  refresh={refresh}
                  setError={setError}
                  seek={seek}
                />
                <Analysis
                  game={game}
                  run={() => setStarting(true)}
                  stop={stop}
                  changeTeam={() => setChangingTeam(true)}
                  changingTeam={changingTeam}
                />
                {game.team === null || changingTeam ? (
                  <TeamPicker
                    key={game.team}
                    game={game}
                    save={chooseTeam}
                    saving={savingTeam}
                    cancel={() => setChangingTeam(false)}
                  />
                ) : (
                  <Lineup key={game.team} game={game} find={find} waiting={waiting} />
                )}
              </div>
              <section id="savedPlayers">
                <div className="titleLine">
                  <h2>
                    Players <small id="playerCount">{game.players.length}</small>
                  </h2>
                  <div className="actions rosterActions">
                    <RemovedPlayers game={game} onRestored={setGame} />
                    <button
                      className="lime"
                      id="add"
                      disabled={!game.ready}
                      onClick={() => select({})}
                    >
                      <Icon name="plus" />
                      New player
                    </button>
                  </div>
                </div>
                <div id="roster">
                  {game.players.map((p) => (
                    <div className="playerResult" key={p.id}>
                      <div className="rosterEntry">
                        <Link href={playerUrl(path, p.id)} className="person">
                          <div className="playerPhoto">
                            <Icon name="shirt" />
                            {p.photo && <Photo src={base + "/profile/" + p.id + "/" + p.photo} />}
                          </div>
                          <div className="meta">
                            <strong>
                              {p.number && <b>#{p.number}</b>}
                              {p.name}
                            </strong>
                            <span>
                              {p.position && p.position + " · "}
                              {p.touches} {p.touches === 1 ? "touch" : "touches"} · {p.included}{" "}
                              included
                            </span>
                            <span>
                              {p.running ? "Scanning · " : ""}
                              {p.sightings
                                ? p.checked + " / " + p.sightings + " sightings checked"
                                : amount(p.views, "saved view")}
                            </span>
                          </div>
                          <Icon name="go" />
                        </Link>
                        <RemovePlayer
                          gameKey={game.key}
                          player={p}
                          disabled={game.busy}
                          onRemoved={setGame}
                        />
                      </div>
                      <PlayerResults game={game} player={p} show={() => setReport(p.id)} />
                    </div>
                  ))}
                  {!game.players.length && (
                    <div className="blank">
                      {game.complete
                        ? "Choose a shirt below or add a player manually."
                        : "Your saved players will appear here."}
                    </div>
                  )}
                </div>
              </section>
              <Pitch game={game} base={base} setGame={setGame} setError={setError} />
              <TeamStats game={game} />
              {game.complete && (
                <Numbers
                  game={game}
                  xi={xi}
                  showAll={() => setXI(null)}
                  select={select}
                />
              )}
            </div>
            <Goals
              game={game}
              base={base}
              setGame={setGame}
              setError={setError}
              watch={(t) => setSeek({ t })}
            />
          </div>
          {selection !== undefined && (
            <PlayerForm
              item={selection.item}
              player={selection.player}
              game={game}
              path={path}
              refresh={refresh}
              close={() => select(undefined)}
            />
          )}
          {processing && (
            <ProcessPlayers
              game={game}
              close={() => setProcessing(false)}
              started={(next) => {
                setGame(next);
                setProcessing(false);
                refresh();
              }}
            />
          )}
          {report && game.players.some((p) => p.id === report) && (
            <PlayerStats
              game={game}
              path={path}
              player={game.players.find((p) => p.id === report)}
              close={() => setReport(null)}
            />
          )}
        </section>
      )}
    </LibraryShell>
  );
}

function MatchPreview({ game, base, refresh, setError, seek }) {
  const [watching, setWatching] = useState(false);
  const movie = useRef(null);
  const poster = useRef(null);
  const position = useRef(0);
  const [preparing, setPreparing] = useState(false);

  async function open() {
    setWatching(true);
    if (game.ready || game.busy || preparing) return;
    setPreparing(true);
    try {
      await api(base + "/prepare", {});
      refresh();
    } catch (err) {
      setError(err.message);
      setWatching(false);
    } finally {
      setPreparing(false);
    }
  }
  // A goal in the list opens the match at that goal.
  useEffect(() => {
    if (!seek) return;
    position.current = seek.t;
    // With the player already open, move the same video to the new goal.
    const video = movie.current;
    if (watching && video?.readyState >= 1) {
      video.currentTime = seek.t;
      video.play().catch(() => {});
      video.closest("#player")?.scrollIntoView({ block: "nearest" });
      return;
    }
    open();
  }, [seek]);
  function close() {
    const video = movie.current;
    video.pause();
    if (video.readyState >= 1) position.current = video.ended ? 0 : video.currentTime;
    setWatching(false);
    requestAnimationFrame(() => poster.current?.focus());
  }
  if (watching) {
    return (
      <Video
        data={game}
        scope={base}
        video={movie}
        startAt={position.current}
        onClose={close}
        setError={setError}
      />
    );
  }
  return (
    <button
      ref={poster}
      className="cover"
      onClick={open}
      disabled={game.team === null && game.busy && !game.ready}
      aria-label={position.current ? "Resume match at " + stamp(position.current) : "Play match"}
      title="Watch the match on this page"
    >
      <Icon name="pitch" />
      <Photo key={String(game.ready)} id="poster" src={base + "/poster"} />
      <span className="watchPlay">
        <Icon name="playIcon" />
      </span>
      <span id="length">{stamp(game.duration)}</span>
    </button>
  );
}

const teamLabel = (team) => (team === "Both" ? "Both teams" : team);

function TeamPicker({ game, save, saving, cancel }) {
  const [choice, choose] = useState(game.team);
  const enabled = !saving && !game.busy && (game.needs_team || !!game.team);
  const sampled = Object.keys(game.team_examples || {}).length;
  return (
    <form
      className="panel teamPicker"
      onSubmit={(e) => {
        e.preventDefault();
        if (enabled && choice && choice !== game.team) save(choice);
      }}
    >
      <div className="titleLine">
        <h2>
          <Icon name="shirt" />
          Team to scan
        </h2>
        {game.team && (
          <button className="flat" type="button" onClick={cancel} disabled={saving}>
            Cancel
          </button>
        )}
      </div>
      <p>
        {!game.team && !game.needs_team
          ? "After the first five minutes, choose which shirts to follow."
          : !game.team && sampled < 2
            ? "Some shirts were unclear. Choose a colour or scan both teams."
            : "Choose one kit to skip opposition numbers, or scan both teams."}
      </p>
      <div className="kitChoices" role="group" aria-label="Team to scan">
        {["Purple", "Red", "Both"].map((kit) => {
          const sample = game.team_examples?.[kit];
          return (
            <button
              type="button"
              key={kit}
              className={kit}
              disabled={!enabled}
              aria-pressed={choice === kit}
              onClick={() => choose(kit)}
              title={sample && "Opening sample at " + stamp(sample.t)}
            >
              {sample ? (
                <img src={"data:image/jpeg;base64," + sample.image} alt="" />
              ) : (
                <span>
                  <Icon name="shirt" />
                  {kit === "Both" && <Icon name="shirt" />}
                </span>
              )}
              {teamLabel(kit)}
            </button>
          );
        })}
      </div>
      <button
        id="continueTeam"
        className="lime"
        disabled={!enabled || !choice || choice === game.team}
      >
        {saving ? "Saving…" : game.team ? "Apply team" : "Continue analysis"}
        <Icon name="arrow" />
      </button>
    </form>
  );
}

function Analysis({ game: g, run, stop, changeTeam, changingTeam }) {
  const preview = g.team === null;
  const choosing = preview && g.needs_team && !g.busy;
  const seconds = g.needs_team ? 300 : g.sample_seconds;
  const jobs = Object.values(g.processing?.results || {});
  const batch = g.operation === "Processing players" && jobs.length > 0;
  const finished = jobs.filter((job) => ["done", "error"].includes(job.state)).length;
  const tracking = batch && g.match && !g.match.ready;
  const progress = tracking
    ? Math.floor((100 * g.match.scanned) / g.match.minutes)
    : batch
      ? Math.floor((100 * finished) / jobs.length)
      : preview
        ? Math.floor(seconds / 3)
        : g.percent;
  const phase = g.error
    ? "Check game"
    : choosing
      ? "Choose team"
      : g.busy
        ? "Processing"
        : g.complete
          ? "Complete"
          : g.percent
            ? "Paused"
            : "Ready";
  const info = g.busy
    ? g.message
    : preview
      ? choosing
        ? "First 5 minutes checked"
        : "Check the first 5 minutes"
      : g.complete
        ? amount(g.numbers.length, "likely number") + " found"
        : g.percent
          ? "Resume analysis"
          : "Ready for analysis";
  return (
    <div className="panel analysis">
      <div className="titleLine">
        <h2>{batch ? "Player analysis" : "Game analysis"}</h2>
        <span className="pill" id="phase">
          {phase}
        </span>
      </div>
      <div className="progressLabel" role="status">
        <strong id="progressName">{info}</strong>
        <b id="pct">
          {tracking
            ? progress + "%"
            : batch
              ? finished + " / " + jobs.length
              : preview
                ? stamp(seconds).slice(3) + " / 5:00"
                : progress + "%"}
        </b>
      </div>
      <progress
        id="progress"
        max="100"
        value={progress}
        aria-label={batch ? "Players processed" : preview ? "First five minutes" : "Game analysis"}
      />
      {g.team && (
        <div className="scanTeam">
          <span className={g.team}>
            <Icon name="shirt" />
            {teamLabel(g.team)}
          </span>
          {!g.busy && !changingTeam && (
            <button type="button" className="flat" id="changeTeam" onClick={changeTeam}>
              Change team
            </button>
          )}
        </div>
      )}
      <div className="stages" id="steps">
        {g.stages.map((name, i) => (
          <span className={g.done[i] >= 1 ? "done" : g.stage === i ? "active" : ""} key={name}>
            {g.done[i] >= 1 ? <Icon name="tick" /> : <i />}
            {name}
          </span>
        ))}
        {g.match && (g.match.scanned > 0 || tracking) && (
          <span className={g.match.ready ? "done" : tracking ? "active" : ""}>
            {g.match.ready ? <Icon name="tick" /> : <i />}
            Match tracking
          </span>
        )}
      </div>
      {g.match?.summary && !tracking && (
        <p id="matchSummary">
          Whole match tracked once for every player ·{" "}
          {g.match.summary.involvements_in_play.toLocaleString()} touches found · ball followed in{" "}
          {Math.round(100 * (g.match.summary.ball_seen_in_play ?? g.match.summary.ball_seen))}% of
          play. Every result is an estimate until confirmed.
          {g.match.summary.goals?.length > 0 && (
            <>
              {" "}
              {amount(g.match.summary.goals.length, "goal moment")} found
              {". Name the scorers under Goals."}
            </>
          )}
        </p>
      )}
      {g.cameras?.length > 0 && (
        <p id="gameCameras">
          This game uses {amount(g.cameras.length + 1, "camera")} from its folder: the match
          recording and{" "}
          {g.cameras
            .map((name) => name.replace(/\s+\d{2}\.\d{2}\.\d{4} \d{2}\.\d{2}$/, ""))
            .join(", ")}
          . They are lined up by sound when the game is processed. A recording that does not line up
          is treated as a different match.
        </p>
      )}
      {g.match?.note && <p role="status">{g.match.note}</p>}
      <div className="titleLine">
        <p id="estimate">
          {tracking
            ? "Tracking every player and the ball once · " + eta(g.match.eta) + " left"
            : batch
              ? amount(finished, "player") + " processed"
              : preview
                ? "Full scan · " + eta(g.eta)
                : g.complete
                  ? g.busy
                    ? "Player analysis in progress"
                    : "Ready for player review"
                  : (g.busy ? "Remaining · " : "Estimate · ") + eta(g.eta)}
        </p>
        {g.busy ? (
          <button id="stop" onClick={stop}>
            Stop
          </button>
        ) : (
          !g.complete &&
          !choosing &&
          !changingTeam && (
            <button className="lime" id="analyse" onClick={run}>
              {preview ? "Check shirts" : g.percent ? "Resume" : "Analyse game"}
            </button>
          )
        )}
      </div>
    </div>
  );
}

function Lineup({ game: g, find, waiting }) {
  const kits = g.team && g.team !== "Both" ? [g.team] : ["Purple", "Red"];
  const [kit, setKit] = useState(kits[0]);
  const [minute, setMinute] = useState(null);
  const kickoff = minute ?? g.opening;
  return (
    <form
      className="panel xi"
      onSubmit={(e) => {
        e.preventDefault();
        find({ kit, kickoff: Number(kickoff) * 60 });
      }}
    >
      <h2>
        <Icon name="pitch" />
        Starting XI
      </h2>
      <p>Find likely starters from the first 30 minutes of play.</p>
      <div className="options">
        <label>
          Shirts
          <select
            id="kit"
            value={kit}
            disabled={!!waiting || kits.length === 1}
            onChange={(e) => setKit(e.target.value)}
          >
            {kits.map((k) => (
              <option key={k}>{k}</option>
            ))}
          </select>
        </label>
        <label>
          Kick-off (min)
          <input
            id="kickoff"
            type="number"
            value={kickoff}
            required
            min="0"
            max={Math.max(0, Math.ceil(g.duration / 60) - 1)}
            disabled={!!waiting}
            onChange={(e) => setMinute(e.target.value)}
          />
        </label>
      </div>
      <button id="findXI" disabled={!!waiting}>
        <Icon name="lookup" />
        Find starting XI
      </button>
      <p id="xiTime">
        {g.complete
          ? g.opening && minute == null
            ? "Estimated kick-off · search takes seconds"
            : "Uses saved analysis · a few seconds"
          : (waiting ? "Queued · " : "Estimate · ") + eta(g.eta) + " including analysis"}
      </p>
    </form>
  );
}

function Numbers({ game, xi, showAll, select }) {
  const board = useRef(null);
  const results = xi?.items || game.numbers;
  const shared = [...new Set(results.filter((n) => n.variant).map((n) => n.kit + " #" + n.number))];
  useEffect(() => {
    if (xi) board.current.scrollIntoView({ block: "nearest", behavior: "smooth" });
  }, [xi]);
  return (
    <section id="detected" ref={board}>
      <div className="titleLine">
        <h2>
          <span id="resultTitle">
            {xi ? xi.kit + " · Possible starting XI" : "Suggested numbers"}
          </span>
          <small id="suggestions">{results.length}</small>
        </h2>
        {xi && (
          <button id="all" onClick={showAll}>
            All numbers
          </button>
        )}
      </div>
      <p className="description" id="explain">
        {xi
          ? "Up to 11 recurring shirts in the first 30 minutes from " +
            stamp(xi.kickoff) +
            ". Check the numbers and who actually started."
          : "Select a shirt to name a player or change a saved name. This scan looks for white digits on " +
            (game.team === "Both" || !game.team ? "purple and red" : game.team.toLowerCase()) +
            " shirts."}
      </p>
      {shared.length > 0 && (
        <p className="sharedNumber">
          <Icon name="shirt" />
          {shared.join(", ")} ·{" "}
          {shared.length === 1 ? "Two players share this number." : "These numbers are shared."}{" "}
          Open each portrait for a separate profile.
        </p>
      )}
      <div id="kits">
        {["Purple", "Red"].map((kit) => {
          const items = results.filter((i) => i.kit === kit);
          return (
            items.length > 0 && (
              <div key={kit} className={"team " + kit}>
                <h3>
                  <Icon name="shirt" />
                  {kit}
                </h3>
                <div className="numbers">
                  {items.map((a) => {
                    const saved = game.players.find(
                      (p) =>
                        p.number === a.number &&
                        p.kit === kit &&
                        (p.variant || null) === (a.variant || null),
                    );
                    const suffix = a.variant
                      ? saved?.position || (a.variant === "dark" ? "A" : "B")
                      : "";
                    const label = "#" + a.number + (suffix ? " · " + suffix : "");
                    const card = a.variant ? "number sharedShirt" : "number";
                    const photo = (
                      <Photo
                        src={gameApi(game.key) + "/shirt-photo/" + a.index}
                        alt={(saved?.name || "Shirt") + " at " + stamp(a.t)}
                      />
                    );
                    const action = saved
                      ? "Rename " + saved.name + " · " + kit + " " + label
                      : "Check " + kit + " " + label + " at " + stamp(a.t);
                    return (
                      <button
                        key={a.index}
                        className={card}
                        title={action}
                        aria-label={action}
                        disabled={!game.ready}
                        onClick={() => select({ item: a, player: saved })}
                      >
                        <span className="portrait">{photo}</span>
                        <strong>{label}</strong>
                        {saved && <Icon name="tick" />}
                      </button>
                    );
                  })}
                </div>
              </div>
            )
          );
        })}
        {!results.length && (
          <div className="blank">
            {xi
              ? "No reliable matches in this window. Check the kit and kick-off time."
              : "No clear repeated numbers found. Add a player and click their shirt in the editor."}
          </div>
        )}
      </div>
    </section>
  );
}

function PlayerForm({ item, player, game, path, refresh, close }) {
  const router = useRouter();
  const base = gameApi(game.key);
  const nameInput = useRef(null);
  useEffect(() => {
    nameInput.current.focus();
  }, []);
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  async function save(e) {
    e.preventDefault();
    if (saving) return;
    const stay = e.nativeEvent.submitter?.value === "stay";
    setError("");
    setSaving(true);
    try {
      if (player) {
        const name = nameInput.current.value.trim();
        if (name !== player.name) {
          await api("/g/" + game.key + "/" + player.id + "/rename", {
            key: game.key, id: player.id, name,
          });
        }
        close();
        refresh();
        return;
      }
      const { id } = await api(base + "/add-player", {
        ...Object.fromEntries(new FormData(e.currentTarget)),
        index: item?.index,
        activate: !stay,
      });
      if (stay) {
        close();
        refresh();
        return;
      }
      await router.push(playerUrl(path, id));
    } catch (err) {
      setError(err.message);
      setSaving(false);
    }
  }
  return (
    <Dialog id="addDialog" aria-labelledby="playerTitle" onClose={close} locked={saving}>
      <form id="playerForm" onSubmit={save}>
        <div className="titleLine">
          <h2 id="playerTitle">{player ? "Rename player" : item ? "Check player" : "New player"}</h2>
          <button
            type="button"
            id="close"
            className="icon"
            aria-label="Close"
            onClick={close}
            disabled={saving}
          >
            <Icon name="x" />
          </button>
        </div>
        {item && (
          <div id="evidence">
            <Photo
              alt="Selected shirt"
              id="selectedPhoto"
              src={base + "/shirt-photo/" + item.index}
            />
            <div>
              <strong id="sampleTitle">
                {player
                  ? [item.kit + " #" + player.number, player.position].filter(Boolean).join(" · ")
                  : item.kit + " · " + stamp(item.t)}
              </strong>
              <p id="context">{player ? stamp(item.t) : amount(item.passages, "possible passage")}</p>
            </div>
          </div>
        )}
        <label>
          Player name
          <input
            id="personName"
            ref={nameInput}
            name="name"
            maxLength={48}
            required
            autoComplete="off"
            onFocus={(e) => e.target.select()}
            placeholder="Player name"
            defaultValue={
              player ? player.name : item
                ? item.kit +
                  " " +
                  item.number +
                  (item.variant ? (item.variant === "dark" ? " A" : " B") : "")
                : ""
            }
          />
        </label>
        {!player && (
          <>
            <label>
              Shirt number
              <input
                id="number"
                name="number"
                inputMode="numeric"
                maxLength={3}
                pattern="[0-9]{0,3}"
                placeholder="Optional"
                defaultValue={item?.number}
              />
            </label>
            {item?.variant && (
              <label>
                Position (optional)
                <input name="position" maxLength={5} placeholder="CB, CF…" pattern="[a-zA-Z]{0,5}" />
              </label>
            )}
            <p id="formNote">
              {game.busy
                ? "You can save players while processing continues. The current scan keeps its original selection."
                : item
                  ? "Save to stay on this page and name more shirts. Opening the player also starts a search for possible touches."
                  : "Choose the player’s shirt in the editor to start their profile."}
            </p>
          </>
        )}
        {error && (
          <p id="formError" role="alert">
            {error}
          </p>
        )}
        <div className="actions">
          <button type={player ? "button" : "submit"} value="stay" onClick={player ? close : undefined} disabled={saving}>
            {player ? "Cancel" : "Save player"}
          </button>
          <button type="submit" className="lime" id="create" disabled={saving}>
            {player ? "Save name" : <>Save and open <Icon name="arrow" /></>}
          </button>
        </div>
      </form>
    </Dialog>
  );
}

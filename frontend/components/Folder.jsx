import { useState, useEffect, useCallback } from "react";
import Link from "next/link";
import {
  api,
  amount,
  gameApi,
  gameName,
  gameUrl,
  folderUrl,
  human,
  queryFor,
} from "../lib/football";
import { WeekVideos } from "./WeekVideos";
import { Icon } from "./Icons";
import { LibraryShell, Photo } from "./Shell";

const clubs = ["Bulletboys", "Winchmore Hill", "Norsemen", "Mayfield"];
function Badge({ club }) {
  return <span className="badge">{["BB", "WH", "N", "M"][clubs.indexOf(club)]}</span>;
}

const clubKey = (name) => name.replace(/[_ -]/g, "").toLowerCase();

function VideoOrigin({ path, showPath = false }) {
  const [folder, ...rest] = path.split("/").slice(0, -1);
  const name = folder || "Football";
  const index = clubs.findIndex((club) => clubKey(club) === clubKey(name));
  const club = clubs[index];
  return (
    <div className="videoOrigin">
      <span className={club ? "clubTag club" + index : "clubTag"}>
        {club && <i aria-hidden="true" />}
        {club || human(name)}
      </span>
      {showPath && rest.length > 0 && <span>{human(rest.join(" / "))}</span>}
    </div>
  );
}

function RecentGames({ games }) {
  return (
    <section id="recentSection">
      <h2>Recent games</h2>
      <div id="recent">
        {games.map((g) => (
          <Link className="recent" href={gameUrl(g.path)} key={g.path}>
            <div className="mini">
              <Icon name="file" />
              {g.key && <Photo src={gameApi(g.key) + "/poster"} />}
            </div>
            <div className="meta">
              <strong>{gameName(g.filename)}</strong>
              <VideoOrigin path={g.path} showPath />
            </div>
            {g.key && (
              <>
                <div className="recentStats">
                  <span>{amount(g.players, "player")}</span>
                  <span>{amount(g.numbers, "number")}</span>
                </div>
                <span className="pill">
                  {g.error ? (
                    "Check game"
                  ) : g.busy ? (
                    g.team === null ? (
                      g.operation
                    ) : (
                      g.operation + " · " + g.percent + "%"
                    )
                  ) : g.needs_team ? (
                    "Choose team"
                  ) : g.complete ? (
                    <>
                      <Icon name="tick" />
                      Analysed
                    </>
                  ) : (
                    g.percent + "% complete"
                  )}
                </span>
              </>
            )}
            <Icon name="go" />
          </Link>
        ))}
      </div>
    </section>
  );
}
const progressLabels = { not_started: "Not started", started: "Started", finished: "Finished" };

function FolderCard({ folder, onSaved }) {
  const [saving, setSaving] = useState(null);
  const [error, setError] = useState("");
  const status = saving || folder.progress;
  const name = human(folder.name);

  async function change(progress) {
    setError("");
    setSaving(progress);
    try {
      const updated = await api(
        "/api/folder-progress",
        { path: folder.path, progress },
        { keepalive: true },
      );
      onSaved(updated);
    } catch (e) {
      setError(e.message);
    } finally {
      setSaving(null);
    }
  }

  return (
    <div className="folderCard" data-progress={status}>
      <Link href={folderUrl(folder.path)} className="folder" title={folder.name}>
        <Icon name="folder" />
        <span>{name}</span>
        <Icon name="go" />
      </Link>
      {status && (
        <label className="folderProgress" title={"Change progress for " + name}>
          <span className="progressTrack" aria-hidden="true">
            <i />
          </span>
          <span aria-hidden="true">{saving ? "Saving…" : progressLabels[status]}</span>
          <Icon name="go" />
          <select
            aria-label={"Progress for " + name}
            disabled={!!saving}
            value={status}
            onChange={(e) => change(e.target.value)}
          >
            {Object.entries(progressLabels).map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </select>
        </label>
      )}
      {error && (
        <div className="progressError" role="alert">
          {error}
        </div>
      )}
    </div>
  );
}

export function Folder({ path }) {
  const [data, setData] = useState(null);
  const [error, setError] = useState("");
  const [filter, setFilter] = useState("");
  const [revision, reload] = useState(0);
  const refresh = useCallback(() => reload((v) => v + 1), []);
  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    let timer;
    async function load() {
      try {
        const folder = await api("/api/folder?" + queryFor(path), null, { signal });
        if (signal.aborted) return;
        setError("");
        setData(folder);
        if (folder.recent.some((g) => g.busy) || folder.videos.some((v) => v.game?.busy)) {
          const update = async () => {
            try {
              const games = await api("/api/recent", null, { signal });
              if (signal.aborted) return;
              const recent = folder.recent.map((r) => games.find((g) => g.path === r.path) || r);
              const videos = folder.videos.map((v) => ({
                ...v,
                game: games.find((g) => g.path === v.path) || v.game,
              }));
              setData((current) => ({ ...current, recent, videos }));
              if (games.some((g) => g.busy)) timer = setTimeout(update, 2500);
            } catch (e) {
              if (!signal.aborted) setError(e.message);
            }
          };
          timer = setTimeout(update, 2500);
        }
      } catch (e) {
        if (!signal.aborted) setError(e.message);
      }
    }
    load();
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [path, revision]);
  function onSaved({ path, progress }) {
    setData((current) => ({
      ...current,
      folders: current.folders.map((f) => (f.path === path ? { ...f, progress } : f)),
    }));
  }
  const title = data?.club || (path ? human(path.split("/").at(-1)) : "Football library");
  return (
    <LibraryShell
      path={path}
      title={title}
      error={error || data?.progress_error}
      onReload={refresh}
    >
      {data && (
        <FolderContents
          data={data}
          filter={filter}
          setFilter={setFilter}
          title={title}
          onSaved={onSaved}
          onRefresh={refresh}
        />
      )}
    </LibraryShell>
  );
}

function FolderContents({ data, filter, setFilter, title, onSaved, onRefresh }) {
  const { club, path } = data;
  const query = human(filter.trim()).toLowerCase();
  const matches = (v) => human(v.name).toLowerCase().includes(query);
  const featured = data.folders
    .filter((f) => f.club && matches(f))
    .sort((a, b) => clubs.indexOf(a.club) - clubs.indexOf(b.club));
  const folders = data.folders.filter((f) => !f.club && matches(f));
  const videos = data.videos.filter(matches);
  const showVideos = videos.length > 0 || (!query && data.clip_tools?.path);
  const heading = (
    <div>
      <h1 id="folderTitle">{title}</h1>
      <p className="path">
        <Icon name="disk" />
        <span id="sourcePath">{data.root + (path ? "/" + path : "")}</span>
      </p>
    </div>
  );
  return (
    <section id="browse">
      <div className="heading">
        {club ? (
          <div className={"clubIdentity club" + clubs.indexOf(club)}>
            <Badge club={club} />
            {heading}
          </div>
        ) : (
          heading
        )}
        <label className="search">
          <Icon name="lookup" />
          <input
            type="search"
            id="filter"
            placeholder="Search this folder"
            aria-label="Search this folder"
            value={filter}
            onChange={(e) => setFilter(e.target.value)}
          />
        </label>
      </div>
      {featured.length > 0 && (
        <section id="clubSection">
          <h2>Clubs</h2>
          <div className="clubs" id="clubs">
            {featured.map((f) => (
              <Link
                key={f.path}
                href={folderUrl(f.path)}
                className={"club club" + clubs.indexOf(f.club)}
              >
                <Badge club={f.club} />
                <div>
                  <strong>{f.club}</strong>
                  <span className="openClub">Open club</span>
                </div>
                <Icon name="arrow" />
              </Link>
            ))}
          </div>
        </section>
      )}
      {!query && data.recent.length > 0 && <RecentGames games={data.recent} />}
      {folders.length > 0 && (
        <section id="folderSection">
          <div className="titleLine">
            <h2>
              Folders <small id="numFolders">{folders.length}</small>
            </h2>
            {folders[0].progress && (
              <div className="folderTotals" aria-live="polite">
                <span>{folders.filter((f) => f.progress === "started").length} started</span>
                <span>{folders.filter((f) => f.progress === "finished").length} finished</span>
              </div>
            )}
          </div>
          <div id="folders">
            {folders.map((f) => (
              <FolderCard key={f.path} folder={f} onSaved={onSaved} />
            ))}
          </div>
        </section>
      )}
      {showVideos && (
        <WeekVideos
          key={path}
          data={data}
          videos={videos}
          VideoOrigin={VideoOrigin}
          onRefresh={onRefresh}
        />
      )}
      {!folders.length && !showVideos && !featured.length && (
        <div id="noFiles" className="blank">
          {query ? "No matching folders or videos." : "There are no folders or videos here yet."}
        </div>
      )}
    </section>
  );
}

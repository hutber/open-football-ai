import { useEffect, useRef, useState } from "react";
import { api } from "./football";

// One mounted editor owns one recording/player URL. A different tab can edit another player.
export function usePlayerSession(scope) {
  const [data, setData] = useState(null);
  const [error, setError] = useState("");
  const [disconnected, setDisconnected] = useState("");
  const [missing, setMissing] = useState(false);
  const [writing, setWriting] = useState(false);
  const [saveStatus, setSaveStatus] = useState("");
  const saves = useRef(Promise.resolve());
  const revision = useRef(0);
  const version = useRef(null);
  const paused = writing || saveStatus === "Saving…";
  const player = data?.active;

  useEffect(() => {
    if (paused || missing) return;
    const controller = new AbortController();
    const { signal } = controller;
    let timer;
    async function poll() {
      const token = revision.current;
      let delay = 3000;
      try {
        // Avoid downloading every tracked frame when only the progress message changed.
        const status = version.current === null ? null : await api(scope + "/status", null, { signal });
        if (signal.aborted || token !== revision.current) return;
        if (!status || status.version !== version.current || status.ready !== data?.ready) {
          let snapshot = await api(scope + "/state", null, { signal });
          if (signal.aborted || token !== revision.current) return;
          if (snapshot.needs_touch_search && !snapshot.busy && !scope.endsWith("/game")) {
            snapshot = await api(scope + "/ensure-touches", {}, { signal });
          }
          if (signal.aborted || token !== revision.current) return;
          version.current = snapshot.version;
          setData(snapshot);
          if (snapshot.busy) delay = 800;
        } else {
          setData((old) =>
            Object.keys(status).some((k) => old[k] !== status[k]) ? { ...old, ...status } : old,
          );
          if (status.busy) delay = 800;
        }
        setDisconnected("");
      } catch (e) {
        if (!signal.aborted && e.status === 404) setMissing(true);
        if (!signal.aborted) setDisconnected(e.message);
      } finally {
        if (!signal.aborted) timer = setTimeout(poll, delay);
      }
    }
    poll();
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [scope, paused, data?.ready, missing]);

  function trim(t, cut) {
    if (writing || data.busy) return;
    const token = ++revision.current;
    setSaveStatus("Saving…");
    setError("");
    setData((d) => ({
      ...d,
      active: { ...d.active, events: d.active.events.map((e) => (e.t === t ? { ...e, cut } : e)) },
    }));
    // Apply the cut immediately and persist rapid handle movements in order.
    saves.current = saves.current.then(async () => {
      try {
        const result = await api(
          scope + "/trim",
          { key: data.key, id: player.id, t, cut },
          { keepalive: true },
        );
        if (version.current !== null && result.version === version.current + 1)
          version.current = result.version;
        if (token === revision.current) setSaveStatus("Saved");
      } catch (e) {
        version.current = null;
        setError(e.message);
        if (token === revision.current) setSaveStatus("Save failed");
      }
    });
  }

  async function send(action, body = {}) {
    if (writing) return null;
    setError("");
    setWriting(true);
    try {
      await saves.current;
      const result = await api(scope + "/" + action, { key: data.key, id: player?.id ?? null, ...body });
      if (action !== "new" && action !== "select") {
        const snapshot = await api(scope + "/state");
        version.current = snapshot.version;
        setData(snapshot);
      }
      return result;
    } catch (e) {
      setError(e.message);
      return null;
    } finally {
      setWriting(false);
    }
  }
  return {
    data,
    player,
    missing,
    writing,
    busy: writing || data?.busy,
    send,
    trim,
    saveStatus,
    error: error || disconnected,
    setError,
  };
}

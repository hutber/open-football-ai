import { useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/router";
import { api, highlightsUrl, queryFor } from "../lib/football";
import { Icon } from "./Icons";

const endpoint = "/api/football-clips";
export const cleanEdit = (v) =>
  v.breakdown ||
  /(?: - No score or time|(?:^|[ _-])(?:clips|goals|highlights)[ _-]merged)\.mp4$/i.test(v.name);

export function useClipJob(path, initialJob, onRefresh) {
  const [job, setJob] = useState(initialJob?.running ? initialJob : null);
  const [launching, setLaunching] = useState(false);
  const busy = launching || job?.running;
  const router = useRouter();
  useEffect(() => {
    if (initialJob?.running) setJob(initialJob);
  }, [initialJob]);
  useEffect(() => {
    if (!job?.running) return;
    const controller = new AbortController();
    const { signal } = controller;
    let timer;
    async function poll() {
      try {
        const status = await api(endpoint + "?" + queryFor(path), null, { signal });
        if (signal.aborted) return;
        setJob(status);
        if (status?.running) timer = setTimeout(poll, 1000);
        else {
          onRefresh();
          // The videos are saved. Continue in the editor to fine-tune each cut.
          if (status?.edit && !status.error) router.push(highlightsUrl(status.edit));
        }
      } catch (e) {
        if (!signal.aborted) setJob({ error: true, message: e.message });
      }
    }
    timer = setTimeout(poll, 750);
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [job?.running, path, onRefresh]);

  async function run(action, target = path, edition) {
    setLaunching(true);
    setJob(null);
    try {
      const status = await api(endpoint, { path: target, action, edition });
      setJob(status);
      if (!status.running) onRefresh();
    } catch (e) {
      setJob({ error: true, message: e.message });
    } finally {
      setLaunching(false);
    }
  }
  const status = (job || launching) && (
    <div role="status" className={"clipStatus" + (job?.error ? " clipError" : "")}>
      <Icon name={busy ? "clock" : job?.error ? "x" : "film"} />
      <b>Football clips</b>
      <span>{job?.message || "Opening Football Clips…"}</span>
      {!busy && job?.edit && <Link href={highlightsUrl(job.edit)}>Fine-tune highlights</Link>}
      {!busy && (
        <button className="icon" aria-label="Dismiss status" onClick={() => setJob(null)}>
          <Icon name="x" />
        </button>
      )}
    </div>
  );
  return { busy, run, status };
}

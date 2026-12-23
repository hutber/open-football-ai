const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

function post(url, json, signal) {
  return fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: json,
    signal,
  });
}

// A retry always uses the same download ID and byte offset.
async function receive(url, body, { signal, report }) {
  const json = JSON.stringify(body);
  let retries = 0;
  let waits = 0;
  for (;;) {
    signal?.throwIfAborted();
    try {
      const response = await post(url, json, signal);
      if (response.status === 202) return await response.json();
      if (response.ok) {
        const blob = await response.blob();
        const length = Number(response.headers.get("Content-Length"));
        if (
          blob.size &&
          (!length || response.headers.has("Content-Encoding") || blob.size === length)
        )
          return { blob, headers: response.headers };
      } else {
        const info = await response.json().catch(() => ({}));
        if (
          report &&
          (response.status === 409 ||
            (response.status === 400 && info.error?.startsWith("Another clip is being prepared")))
        ) {
          if (++waits > 12)
            throw Error(
              "The renderer is still busy. Your edits are here. Try downloading again shortly.",
            );
          report("Waiting for the current clip to finish. Your download will retry automatically…");
          await wait(Math.min(5000, 1000 * waits));
          continue;
        }
        if (![502, 503, 504].includes(response.status))
          throw Error(info.error || "Could not prepare this clip. Please try again.");
      }
    } catch (error) {
      if (signal?.aborted || !(error instanceof TypeError || error.name === "AbortError"))
        throw error;
    }
    if (++retries > 2)
      throw Error(
        report
          ? "Lost connection to Touchline. Your edits are still here. Click Download MP4 to retry."
          : "Could not load the preview. Check that Touchline is running and try again.",
      );
    report?.("Download interrupted. Retrying " + retries + " of 2…");
    await wait(1000 * retries);
  }
}

export async function requestClip(url, body, options = {}) {
  const { report } = options;
  if (!report) return receive(url, body, options); // JPEG preview
  const download = crypto.randomUUID().replaceAll("-", "");
  const parts = [];
  let offset = 0;
  let size;
  // Upload the edits including LUTs just once. Polls and retries only need a ticket.
  let part = await receive(url, { ...body, download }, options);
  for (;;) {
    if (part.progress !== undefined) {
      report("Rendering clip on this computer… " + part.progress + "%");
      await wait(600);
    } else {
      const { blob, headers } = part;
      if (!headers.has("X-Clip-Size")) return part; // Older local server
      size ??= Number(headers.get("X-Clip-Size"));
      if (
        !Number.isSafeInteger(size) ||
        size !== Number(headers.get("X-Clip-Size")) ||
        headers.get("X-Clip-Offset") !== String(offset) ||
        offset + blob.size > size
      )
        throw Error("The clip transfer was incomplete. Click Download MP4 to try again.");
      parts.push(blob);
      offset += blob.size;
      report("Downloading MP4… " + Math.floor((100 * offset) / size) + "%");
      if (offset === size) {
        // The server also expires abandoned files if this acknowledgement is lost.
        post(url, JSON.stringify({ download, done: true })).catch(() => {});
        return { blob: new Blob(parts, { type: "video/mp4" }), headers };
      }
    }
    part = await receive(url, { download, offset }, options);
  }
}

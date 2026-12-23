export function draw(video, canvas, state, player, pending, segments) {
  const ctx = canvas.getContext("2d");
  if (!state) return;
  const t = video.currentTime;
  ctx.clearRect(0, 0, canvas.width, canvas.height);
  if (pending && Math.abs(t - pending.t) < 0.15) {
    const { x, y } = pending;
    ctx.strokeStyle = "#15191c";
    ctx.lineWidth = 8;
    ctx.beginPath();
    ctx.arc(x, y, 31, 0, Math.PI * 2);
    ctx.stroke();
    ctx.strokeStyle = "#c1ff6f";
    ctx.lineWidth = 4;
    ctx.stroke();
    return;
  }
  for (const { rows, seed } of segments) {
    if (!rows.length || t < rows[0].t - 0.1 || t > rows.at(-1).t + 0.1) continue;
    const r = rows.find((row) => Math.abs(row.t - t) < 0.09);
    if (!r) continue;
    const [x, y, w, h] = r.box,
      left = x - 8,
      top = y - 9;
    const accent = seed.profile ? "#ffda81" : "#c0ff73";
    ctx.strokeStyle = accent;
    ctx.lineWidth = 4;
    ctx.shadowColor = "#0009";
    ctx.shadowBlur = 6;
    ctx.strokeRect(left, top, w + 16, h + 18);
    ctx.font = "bold 23px system-ui";
    const label = player.name.slice(0, 24) + (seed.profile ? " ?" : "");
    const length = ctx.measureText(label).width + 24;
    const bx = Math.max(0, Math.min(x + w / 2 - length / 2, state.width - length));
    const by = Math.max(0, top - 48);
    ctx.fillStyle = accent;
    ctx.beginPath();
    ctx.roundRect(bx, by, length, 37, 7);
    ctx.fill();
    ctx.shadowBlur = 0;
    ctx.fillStyle = "#131a0e";
    ctx.fillText(label, bx + 12, by + 27);
    if (r.ball) {
      ctx.strokeStyle = "#fff";
      ctx.lineWidth = 2.8;
      ctx.beginPath();
      ctx.arc(r.ball[0], r.ball[1], r.ball[2] * 0.75 + 5, 0, Math.PI * 2);
      ctx.stroke();
    }
    return;
  }
}

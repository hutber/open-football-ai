export function Icon({ name }) {
  return (
    <svg aria-hidden="true">
      <use href={"#" + name} />
    </svg>
  );
}
export function Symbols() {
  return (
    <svg className="symbols" aria-hidden="true">
      <defs>
        <symbol id="pitch" viewBox="0 0 24 24">
          <rect x="2" y="4" width="20" height="16" rx="2" />
          <path d="M12 4v16M2 9h3v6H2m20 0h-3V9h3" />
          <circle cx="12" cy="12" r="3.5" />
        </symbol>
        <symbol id="lock" viewBox="0 0 24 24">
          <rect x="5" y="10" width="14" height="11" rx="2" />
          <path d="M8 10V7a4 4 0 1 1 8 0v3m-4 4v3" />
        </symbol>
        <symbol id="folder" viewBox="0 0 24 24">
          <path d="M2 19V5a2 2 0 0 1 2-2h5l3 3h8a2 2 0 0 1 2 2v11a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2Z" />
          <path d="M2 10h20" />
        </symbol>
        <symbol id="file" viewBox="0 0 24 24">
          <rect x="2" y="4" width="20" height="16" rx="3" />
          <path d="m10 9 5 3-5 3Z" />
        </symbol>
        <symbol id="goal" viewBox="0 0 24 24">
          <path d="M3 20V5h18v15M3 10h18M9 5v9m6-9v9" />
          <circle cx="12" cy="18" r="2.5" />
        </symbol>
        <symbol id="assist" viewBox="0 0 24 24">
          <circle cx="5.5" cy="18.5" r="2.5" />
          <path d="m8.5 15.5 5-5" strokeDasharray="1.5 3" />
          <circle cx="17.5" cy="6.5" r="4" />
          <circle cx="17.5" cy="6.5" r="0.8" />
        </symbol>
        <symbol id="shot" viewBox="0 0 24 24">
          <circle cx="16" cy="12" r="5" />
          <path d="M3 7h6m-7 5h6m-5 5h6" />
        </symbol>
        <symbol id="pass" viewBox="0 0 24 24">
          <circle cx="5.5" cy="18.5" r="2.5" />
          <path d="M9 15 19 5m0 0h-6m6 0v6" />
        </symbol>
        <symbol id="miss" viewBox="0 0 24 24">
          <circle cx="5.5" cy="18.5" r="2.5" />
          <path d="m9 15 3-3m3-8 6 6m0-6-6 6" />
        </symbol>
        <symbol id="tackle" viewBox="0 0 24 24">
          <path d="M12 3 5 6v6c0 4 3 7 7 9 4-2 7-5 7-9V6Z" />
        </symbol>
        <symbol id="intercept" viewBox="0 0 24 24">
          <path d="M2 12h11m-4-4 4 4-4 4m9-12v16" />
        </symbol>
        <symbol id="film" viewBox="0 0 24 24">
          <rect x="2" y="3" width="20" height="18" rx="2" />
          <path d="M6 3v18M18 3v18M2 9h4m-4 6h4m12-6h4m-4 6h4M6 12h12" />
        </symbol>
        <symbol id="go" viewBox="0 0 24 24">
          <path d="m9 6 6 6-6 6" />
        </symbol>
        <symbol id="arrow" viewBox="0 0 24 24">
          <path d="M4 12h16m-7-7 7 7-7 7" />
        </symbol>
        <symbol id="lookup" viewBox="0 0 24 24">
          <circle cx="10" cy="10" r="7" />
          <path d="m15 15 6 6" />
        </symbol>
        <symbol id="tick" viewBox="0 0 24 24">
          <path d="m4 12 5 5L20 6" />
        </symbol>
        <symbol id="plus" viewBox="0 0 24 24">
          <path d="M5 12h14M12 5v14" />
        </symbol>
        <symbol id="x" viewBox="0 0 24 24">
          <path d="M5 5l14 14M5 19 19 5" />
        </symbol>
        <symbol id="clock" viewBox="0 0 24 24">
          <circle cx="12" cy="12" r="9" />
          <path d="M12 7v5l3 2" />
        </symbol>
        <symbol id="shirt" viewBox="0 0 24 24">
          <path d="M8 3 2 6l2 5 2-1v11h12V10l2 1 2-5-6-3a4 4 0 0 1-8 0Z" />
        </symbol>
        <symbol id="disk" viewBox="0 0 24 24">
          <rect x="3" y="4" width="18" height="7" rx="2" />
          <rect x="3" y="13" width="18" height="7" rx="2" />
          <path d="M7 7.5h1m-1 9h1" />
        </symbol>
        <symbol id="refresh" viewBox="0 0 24 24">
          <path d="M20 4v6h-6M4 20v-6h6M4.5 9a8 8 0 0 1 15.2 0M19.5 15a8 8 0 0 1-15.2 0" />
        </symbol>
        <symbol id="repeat" viewBox="0 0 24 24">
          <path d="m16 2 4 4-4 4M20 6H7a4 4 0 0 0-4 4v2m5 10-4-4 4-4M4 18h13a4 4 0 0 0 4-4v-2" />
        </symbol>
        <symbol id="scissors" viewBox="0 0 24 24">
          <circle cx="6" cy="6" r="3" />
          <circle cx="6" cy="18" r="3" />
          <path d="m8 8 12 12M8 16 20 4" />
        </symbol>
        <symbol id="download" viewBox="0 0 24 24">
          <path d="M12 3v12m-5-5 5 5 5-5M4 15v5h16v-5" />
        </symbol>
        <symbol id="target" viewBox="0 0 24 24">
          <path d="M3 8V3h5m8 0h5v5M3 16v5h5m8 0h5v-5" />
          <circle cx="12" cy="12" r="4" />
        </symbol>
        <symbol id="left" viewBox="0 0 24 24">
          <path d="m15 6-6 6 6 6" />
        </symbol>
        <symbol id="right" viewBox="0 0 24 24">
          <path d="m9 6 6 6-6 6" />
        </symbol>
        <symbol id="cross" viewBox="0 0 24 24">
          <path d="m6 6 12 12M18 6 6 18" />
        </symbol>
        <symbol id="restore" viewBox="0 0 24 24">
          <path d="M9 4 3 10l6 6M3 10h11a6 6 0 0 1 0 12h-3" />
        </symbol>
        <symbol id="trash" viewBox="0 0 24 24">
          <path d="M3 6h18M9 6V3h6v3M5 6l1 14a1 1 0 0 0 1 1h10a1 1 0 0 0 1-1l1-14M10 10v7m4-7v7" />
        </symbol>
        <symbol id="pen" viewBox="0 0 24 24">
          <path d="M4 16 16 4l4 4L8 20l-5 1zM13 7l4 4" />
        </symbol>
        <symbol id="playIcon" viewBox="0 0 24 24">
          <path fill="currentColor" d="M6 4v16l14-8z" />
        </symbol>
        <symbol id="pauseIcon" viewBox="0 0 24 24">
          <path strokeWidth="5" d="M7 5v14m10-14v14" />
        </symbol>
        <symbol id="sound" viewBox="0 0 24 24">
          <path d="M4 9h4l5-4v14l-5-4H4zm13 0q3 3 0 6m3-9q5 6 0 12" />
        </symbol>
        <symbol id="silent" viewBox="0 0 24 24">
          <path d="M3 9h4l5-4v14l-5-4H3zm13 0 6 6m0-6-6 6" />
        </symbol>
        <symbol id="widen" viewBox="0 0 24 24">
          <path d="M3 5v14M21 5v14M7 12h10m-3-3 3 3-3 3M10 9l-3 3 3 3" />
        </symbol>
        <symbol id="expand" viewBox="0 0 24 24">
          <path d="M4 9V4h5m6 0h5v5M4 15v5h5m6 0h5v-5" />
        </symbol>
        <symbol id="search" viewBox="0 0 24 24">
          <circle cx="10.5" cy="10.5" r="6.6" />
          <path d="m16 16 5 5" />
        </symbol>
        <symbol id="bookmark" viewBox="0 0 24 24">
          <path d="M6 21V4h12v17l-6-4z" />
        </symbol>
      </defs>
    </svg>
  );
}

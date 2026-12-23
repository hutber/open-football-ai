// What the analysis counted for each team and each player it could name. All estimates.
const columns = [
  ["touches", "Touches"],
  ["passes", "Passes"],
  ["accuracy", "Completed"],
  ["tackles", "Tackles"],
  ["interceptions", "Interceptions"],
  ["headers", "Headers"],
  ["losses", "Lost ball"],
];

function Row({ label, detail, row, team }) {
  return (
    <tr className={team ? "whole" : ""}>
      <th scope="row">
        {label}
        {detail && <span className="detail">{detail}</span>}
      </th>
      {columns.map(([key]) => (
        <td key={key}>{row[key] == null ? "–" : key === "accuracy" ? row[key] + "%" : row[key]}</td>
      ))}
    </tr>
  );
}

export default function TeamStats({ game }) {
  const table = game.teams;
  if (!table?.teams?.length) return null;
  const squad = Object.fromEntries(game.players.map((p) => [p.id, p]));
  // A row is a saved player, or a shirt number nobody has been saved for yet.
  const named = Object.entries(table.players)
    .filter(([uid, row]) => squad[uid] || uid.startsWith(row.kit + " "))
    .sort((a, b) => b[1].touches - a[1].touches);
  return (
    <section id="teamStats" className="panel">
      <div className="titleLine">
        <h2>Match stats</h2>
        <p>
          Estimated from the whole match while the ball was in play. Not checked by a person, so
          these do not count as confirmed.
        </p>
      </div>
      <div className="tableScroll">
        <table>
          <thead>
            <tr>
              <th scope="col">Team or player</th>
              {columns.map(([key, label]) => (
                <th scope="col" key={key}>
                  {label}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {table.teams.map((team) => (
              <Row
                key={team.kit}
                team
                label={team.kit}
                detail={team.share + "% of touches"}
                row={team}
              />
            ))}
            {named.map(([uid, row]) => (
              <Row
                key={uid}
                label={squad[uid] ? squad[uid].name : "No. " + uid.slice(row.kit.length + 1)}
                detail={
                  !squad[uid]
                    ? row.kit + " · not named"
                    : squad[uid].number
                      ? "No. " + squad[uid].number
                      : row.kit
                }
                row={row}
              />
            ))}
          </tbody>
        </table>
      </div>
      {table.teams.map(
        (team) =>
          team.named < 100 && (
            <p key={team.kit} className="tableNote">
              {team.kit}: {team.named}% of touches could be put to a player or shirt number. The
              rest count for the team only.
            </p>
          ),
      )}
    </section>
  );
}

"""Player processing choices and reviewable football events, scoped to a recording."""

from contextlib import contextmanager

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

import veo_event_analysis
from veo_progress import ProgressUnavailable

ACTIONS = (
    "touch",
    "pass_complete",
    "pass_missed",
    "assist",
    "shot",
    "goal",
    "tackle",
    "interception",
    "recovery",
)


@contextmanager
def connection():
    try:
        with psycopg.connect(
            host="127.0.0.1", dbname="touchline", connect_timeout=2, application_name="Touchline"
        ) as db:
            yield db
    except psycopg.Error as exc:
        raise ProgressUnavailable(
            "Player stats are unavailable. Check local PostgreSQL and the touchline.sql setup."
        ) from exc


def settings(key):
    with connection() as db:
        items = db.execute(
            """SELECT player_id, highlights, stats, processed_at IS NOT NULL
               FROM player_processing WHERE game_key = %s""",
            (key,),
        )
        return {
            uid: dict(highlights=clips, stats=stats, has_stats=done) for uid, clips, stats, done in items
        }


def store_choices(game, choices):
    rows = []
    for p in game.data["players"]:
        profile = game.profiles.get(p)
        flags = choices.get(p["id"], {})
        rows.append(
            (
                game.key,
                p["id"],
                str(game.path),
                p["name"],
                profile["number"],
                game.player_kit(p, profile["views"]),
                flags.get("highlights", False),
                flags.get("stats", False),
            )
        )
    with connection() as db:
        db.cursor().executemany(
            """INSERT INTO player_processing
                   (game_key, player_id, source_path, player_name, shirt, kit, highlights, stats)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
               ON CONFLICT (game_key, player_id) DO UPDATE SET
                   player_name=EXCLUDED.player_name, shirt=EXCLUDED.shirt, kit=EXCLUDED.kit,
                   highlights=EXCLUDED.highlights, stats=EXCLUDED.stats""",
            rows,
        )


def rename_player(key, player):
    """Keep label edits independent of any clip or event writes in progress."""
    with connection() as db:
        db.execute(
            "UPDATE player_processing SET player_name=%s WHERE game_key=%s AND player_id=%s",
            (player["name"], key, player["id"]),
        )


def store_clips(key, player):
    with connection() as db:
        db.execute(
            """UPDATE player_processing SET clips=%s
               WHERE game_key=%s AND player_id=%s AND highlights""",
            (
                Jsonb(dict(events=player["events"], reels=player["outputs"])),
                key,
                player["id"],
            ),
        )


def sync(game, player, analyse=False):
    """Keep edits through re-scans and Undo. One event can have several camera observations."""
    identity = game.key, player["id"]
    team = game.player_kit(player, game.profiles.get(player)["views"])
    with connection() as db:
        previous = dict(
            db.execute(
                "SELECT time_us,evidence FROM player_events WHERE game_key=%s AND player_id=%s", identity
            )
        )
    rows = []
    for i, event in enumerate(player["events"], 1):
        time_us = round(event["t"] * 1_000_000)
        old = previous.get(time_us, {})
        evidence = dict(
            source_time=event["t"],
            seed=event.get("seed"),
            manual=event.get("seed") is None,
            box=event.get("box"),
            ball=event.get("ball"),
            team=team,
            angles=[{k: a[k] for k in ("file", "label", "t")} for a in event.get("angles", [])],
        )
        if all(old.get(k) == evidence[k] for k in ("team", "box", "ball")) and "estimate" in old:
            evidence.update(estimate=old["estimate"], version=old.get("version"))
        if event.get("estimate"):
            # The shared match analysis already followed the ball to the next player.
            evidence.update(estimate=event["estimate"], version="match")
        elif analyse and evidence.get("version") != veo_event_analysis.VERSION:
            game.progress(f"{player['name']} · Checking possession {i} of {len(player['events'])}")
            estimate = veo_event_analysis.estimate(game, player, event, team)
            evidence.update(estimate=estimate, version=veo_event_analysis.VERSION)
        tags = evidence.get("estimate", {})
        rows.append(
            (
                *identity,
                time_us,
                Jsonb(evidence),
                tags.get("action", "touch") if tags.get("action") in ACTIONS else "touch",
                tags.get("duel", "unknown"),
                tags.get("possession_lost", False),
                # Left or right foot is never guessed. Only a clear header is pre-filled.
                {"upper": "head", "body": "other"}.get(tags.get("part"), "unknown"),
                tags.get("confidence"),
                tags.get("identity"),
                "match" if evidence.get("version") == "match" else "player",
            )
        )
    with connection() as db:
        updated = db.execute(
            """UPDATE player_processing SET processed_at=now()
               WHERE game_key=%s AND player_id=%s AND stats""",
            identity,
        )
        if not updated.rowcount:
            return
        db.execute(
            "UPDATE player_events SET active=false WHERE game_key=%s AND player_id=%s AND active",
            identity,
        )
        db.cursor().executemany(
            """INSERT INTO player_events AS saved
                   (game_key,player_id,time_us,evidence,action,duel,possession_lost,body_part,
                    confidence,identity,source)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (game_key,player_id,time_us)
               DO UPDATE SET active=true,evidence=EXCLUDED.evidence,confidence=EXCLUDED.confidence,
                 identity=EXCLUDED.identity,source=EXCLUDED.source,
                 body_part=CASE WHEN saved.revision=0 THEN EXCLUDED.body_part ELSE saved.body_part END,
                 action=CASE WHEN saved.revision=0 THEN EXCLUDED.action ELSE saved.action END,
                 duel=CASE WHEN saved.revision=0 THEN EXCLUDED.duel ELSE saved.duel END,
                 possession_lost=CASE WHEN saved.revision=0 THEN EXCLUDED.possession_lost ELSE saved.possession_lost END""",
            rows,
        )
        save_totals(db, identity)


def totals(events, *, estimates=False):
    confirmed = [
        e for e in events if e["verdict"] == "confirmed" or (estimates and e["verdict"] == "pending")
    ]
    complete = sum(e["action"] in ("pass_complete", "assist") for e in confirmed)
    passes = complete + sum(e["action"] == "pass_missed" for e in confirmed)
    return dict(
        touches=len(confirmed),
        pending=sum(e["verdict"] == "pending" for e in events),
        passes=passes,
        completed=complete,
        accuracy=round(100 * complete / passes) if passes else None,
        losses=sum(e["possession_lost"] for e in confirmed),
        won=sum(e["duel"] == "won" for e in confirmed),
        lost=sum(e["duel"] == "lost" for e in confirmed),
        headers_won=sum(e["body_part"] == "head" and e["duel"] == "won" for e in confirmed),
        headers=sum(e["body_part"] == "head" for e in confirmed),
        left=sum(e["body_part"] == "left" for e in confirmed),
        right=sum(e["body_part"] == "right" for e in confirmed),
        shots=sum(e["action"] in ("shot", "goal") for e in confirmed),
        goals=sum(e["action"] == "goal" for e in confirmed),
        assists=sum(e["action"] == "assist" for e in confirmed),
        tackles=sum(e["action"] == "tackle" for e in confirmed),
        interceptions=sum(e["action"] == "interception" for e in confirmed),
        recoveries=sum(e["action"] == "recovery" for e in confirmed),
    )


def summary(events):
    return dict(totals=totals(events), estimates=totals(events, estimates=True))


def save_totals(db, identity):
    """Keep the per-game rollup and the underlying events in the same transaction."""
    events = (
        db.cursor(row_factory=dict_row)
        .execute(
            """SELECT verdict,action,body_part,duel,possession_lost FROM player_events
           WHERE game_key=%s AND player_id=%s AND active""",
            identity,
        )
        .fetchall()
    )
    db.execute(
        "UPDATE player_processing SET match_totals=%s WHERE game_key=%s AND player_id=%s",
        (Jsonb(summary(events)), *identity),
    )


def kinds(key, uid):
    """The action and verdict saved for each of this player's events, by time in microseconds."""
    try:
        with connection() as db:
            rows = db.execute(
                "SELECT time_us,action,verdict FROM player_events WHERE game_key=%s AND player_id=%s AND active",
                (key, uid),
            ).fetchall()
    except ProgressUnavailable:
        return {}
    return {t: dict(action=action, verdict=verdict) for t, action, verdict in rows}


GOAL_REACH = 20.0  # Seconds either side of a goal moment that a saved name still belongs to it.


def goal_times(key):
    """Goal moments from the shared match analysis. An "about" time is only known to the minute."""
    try:
        with connection() as db:
            row = db.execute("SELECT summary->'goals' FROM match_analysis WHERE game_key=%s", (key,)).fetchone()
            named = db.execute(
                """SELECT time_us,scorer,assist,scorer_time_us,assist_time_us FROM match_goals
                   WHERE game_key=%s ORDER BY time_us""",
                (key,),
            ).fetchall()
    except ProgressUnavailable:
        return []
    goals = []
    for g in (row and row[0]) or []:
        goal = dict(t=g["t"], about=bool(g.get("about")), span=g.get("span"), source=g.get("source", ""))
        goal["touches"] = g.get("touches", [])
        # The timed guess moves a little between analysis versions. The nearest saved name is its own.
        near = [n for n in named if abs(n[0] / 1_000_000 - g["t"]) <= GOAL_REACH]
        if near:
            _, scorer, assist, scorer_at, assist_at = min(near, key=lambda n: abs(n[0] / 1_000_000 - g["t"]))
            goal.update(scorer=scorer, assist=assist, scorer_time_us=scorer_at, assist_time_us=assist_at)
        goals.append(goal)
    for when, scorer, assist, scorer_at, assist_at in named:
        # A goal somebody added by hand, which the analysis did not find.
        if all(abs(when / 1_000_000 - g["t"]) > GOAL_REACH for g in goals):
            goals.append(
                dict(t=when / 1_000_000, about=False, span=None, source="added by hand", scorer=scorer,
                     assist=assist, scorer_time_us=scorer_at, assist_time_us=assist_at)
            )
    return sorted(goals, key=lambda g: g["t"])


def remove_goal(key, goal):
    """Take back a goal added by hand. The players' touches stay, as ordinary touches."""
    with connection() as db:
        for role, action in (("scorer", "goal"), ("assist", "assist")):
            old, when = goal.get(role), goal.get(role + "_time_us")
            if old and when is not None:
                db.execute(
                    """UPDATE player_events SET action='touch',revision=revision+1
                       WHERE game_key=%s AND player_id=%s AND time_us=%s AND action=%s""",
                    (key, old, when, action),
                )
                save_totals(db, (key, old))
        db.execute("DELETE FROM match_goals WHERE game_key=%s AND time_us=%s", (key, round(goal["t"] * 1_000_000)))


def name_goal(key, goal, names, times):
    """Save who scored and who assisted, and count both as confirmed on those players' events."""
    with connection() as db:
        for role, action in (("scorer", "goal"), ("assist", "assist")):
            old, when = goal.get(role), goal.get(role + "_time_us")
            if old and when is not None:
                # The touch stays confirmed as the player's. Only what it was changes back.
                db.execute(
                    """UPDATE player_events SET action='touch',revision=revision+1
                       WHERE game_key=%s AND player_id=%s AND time_us=%s AND action=%s""",
                    (key, old, when, action),
                )
                save_totals(db, (key, old))
            if times[role] is not None:
                saved = db.execute(
                    """UPDATE player_events SET verdict='confirmed',action=%s,revision=revision+1
                       WHERE game_key=%s AND player_id=%s AND time_us=%s AND active""",
                    (action, key, names[role], times[role]),
                )
                if not saved.rowcount:
                    raise ValueError("Process this player once before naming them on a goal.")
                save_totals(db, (key, names[role]))
        db.execute("DELETE FROM match_goals WHERE game_key=%s AND abs(time_us-%s)<=%s",
                   (key, round(goal["t"] * 1_000_000), round(GOAL_REACH * 1_000_000)))
        db.execute(
            """INSERT INTO match_goals (game_key,time_us,scorer,assist,scorer_time_us,assist_time_us)
               VALUES (%s,%s,%s,%s,%s,%s)""",
            (key, round(goal["t"] * 1_000_000), names["scorer"], names["assist"], times["scorer"], times["assist"]),
        )


def reviewed_times(key, uid):
    """Seconds of this player's events that someone has confirmed, excluded or edited."""
    try:
        with connection() as db:
            rows = db.execute(
                """SELECT time_us FROM player_events
                   WHERE game_key=%s AND player_id=%s AND (verdict<>'pending' OR revision>0)""",
                (key, uid),
            ).fetchall()
    except ProgressUnavailable:
        return []
    return [row[0] / 1e6 for row in rows]


def team_table(key):
    """Estimated totals for each team and each player or shirt number, from the shared analysis.

    These are the analysis's own counts of what it saw while the ball was in play: nothing here
    has been confirmed by a person, and touches whose team could not be told are left out.
    """
    with connection() as db:
        rows = db.execute(
            """SELECT kit,COALESCE(player_id,evidence->>'who'),action,duel,possession_lost,
                      evidence->>'gained',evidence->>'part'
               FROM match_events WHERE game_key=%s AND in_play AND kit IS NOT NULL""",
            (key,),
        ).fetchall()
    return team_totals(rows)


def team_totals(rows):
    """Totals from rows of (kit, who, action, duel, possession lost, gained by, body part)."""

    def count(found):
        complete = sum(r[2] == "pass_complete" for r in found)
        passes = complete + sum(r[2] == "pass_missed" for r in found)
        return dict(
            touches=len(found),
            passes=passes,
            completed=complete,
            accuracy=round(100 * complete / passes) if passes else None,
            losses=sum(bool(r[4]) for r in found),
            tackles=sum(r[5] == "tackle" for r in found),
            interceptions=sum(r[5] == "interception" for r in found),
            headers=sum(r[6] in ("head", "upper") for r in found),
        )

    teams, players = [], {}
    for kit in sorted({r[0] for r in rows}):
        mine = [r for r in rows if r[0] == kit]
        # A touch is "named" when it went to a saved player or to a shirt number of this team.
        named = [r for r in mine if r[1] and (len(r[1]) == 32 or r[1].startswith(kit + " "))]
        teams.append(
            dict(
                count(mine),
                kit=kit,
                share=round(100 * len(mine) / len(rows)),
                named=round(100 * len(named) / len(mine)),
            )
        )
        for who in {r[1] for r in named}:
            players[who] = dict(count([r for r in named if r[1] == who]), kit=kit)
    return dict(teams=teams, players=players)


def store_match(key, path, result):
    """Replace the shared analysis for a recording. Player reviews live in player_events."""
    kits = ("Purple", "Red")
    rows = [
        (
            key,
            round(e["t"] * 1_000_000),
            e["uid"],
            kits[e["kit"]] if e["kit"] >= 0 else None,
            e["who"] if e["who"] in result["players"] else None,
            e["action"],
            e["duel"],
            e["possession_lost"],
            e["confidence"],
            e["live"],
            Jsonb(
                {k: e[k] for k in ("start", "end", "box", "ball", "part", "contacts", "gained", "who")}
            ),
        )
        for e in result["involvements"]
    ]
    with connection() as db:
        db.execute(
            """INSERT INTO match_analysis (game_key,source_path,version,signature,summary)
               VALUES (%s,%s,%s,%s,%s) ON CONFLICT (game_key) DO UPDATE SET
                 source_path=EXCLUDED.source_path,version=EXCLUDED.version,
                 signature=EXCLUDED.signature,summary=EXCLUDED.summary,updated_at=now()""",
            (key, str(path), result["version"], result["signature"], Jsonb(result["summary"])),
        )
        db.execute("DELETE FROM match_events WHERE game_key=%s", (key,))
        db.cursor().executemany(
            """INSERT INTO match_events
                   (game_key,time_us,track,kit,player_id,action,duel,possession_lost,confidence,
                    in_play,evidence)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
            rows,
        )
        for uid, entry in result["players"].items():
            db.execute(
                "UPDATE player_processing SET tracking=%s WHERE game_key=%s AND player_id=%s",
                (Jsonb(dict(seconds=entry["seconds"], spans=entry["spans"])), key, uid),
            )


def report(key, uid):
    with connection() as db:
        events = (
            db.cursor(row_factory=dict_row)
            .execute(
                """SELECT time_us,evidence,verdict,action,body_part,duel,possession_lost,pitch_x,pitch_y,
                      revision,confidence,identity,source
               FROM player_events WHERE game_key=%s AND player_id=%s AND active ORDER BY time_us""",
                (key, uid),
            )
            .fetchall()
        )
        tracking = db.execute(
            "SELECT tracking FROM player_processing WHERE game_key=%s AND player_id=%s", (key, uid)
        ).fetchone()
    return dict(events=events, tracking=tracking[0] if tracking else None, **summary(events))


def review(key, uid, body):
    x, y = body.get("pitch_x"), body.get("pitch_y")
    if not (
        type(body["time_us"]) is int
        and type(body["revision"]) is int
        and body["verdict"] in ("confirmed", "excluded", "pending")
        and body["action"] in ACTIONS
        and body["body_part"] in ("unknown", "left", "right", "head", "other")
        and body["duel"] in ("unknown", "won", "lost")
        and type(body["possession_lost"]) is bool
        and ((x is None and y is None) or all(type(n) in (float, int) and 0 <= n <= 1 for n in (x, y)))
    ):
        raise ValueError("Check the event details and pitch position.")
    with connection() as db:
        saved = db.execute(
            """UPDATE player_events SET verdict=%s,action=%s,body_part=%s,duel=%s,
                   possession_lost=%s,pitch_x=%s,pitch_y=%s,revision=revision+1
               WHERE game_key=%s AND player_id=%s AND time_us=%s AND active AND revision=%s""",
            (
                body["verdict"],
                body["action"],
                body["body_part"],
                body["duel"],
                body["possession_lost"],
                x,
                y,
                key,
                uid,
                body["time_us"],
                body["revision"],
            ),
        )
        if not saved.rowcount:
            raise ValueError("This event changed. Reopen player stats to load the latest version.")
        save_totals(db, (key, uid))
    return report(key, uid)

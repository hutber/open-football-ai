# Touchline stats target

The full list Touchline works towards: everything an Opta-style feed gives, as far as the
footage allows. Every line gets tested against a real match. Nothing is reported that the
footage cannot support.

Written from knowledge of Opta's event data, not copied from their documentation.

## How to read it

Status of each line:

- `WORKING` produced now, as an estimate
- `PARTIAL` produced now but incomplete or known to be unreliable
- `TODO` not built; reachable from the footage
- `HARD` needs something the footage may not give: the referee, ball height, a close view
  of the goal, or a person's judgement

`Checked` is the last by-eye check against the video: what was sampled and how many were right.
Empty means never checked.

Two foundations unlock most `TODO` lines:

1. Pitch position for every frame (where on the pitch a player or touch is). Not built.
2. A reliable ball track. Working, but the ball is found in under half of in-play frames.

Test match: Week 18, Old Tiffinians 4th v AFC 352. Ten-minute tests use 34:00 to 44:00.

Last full review: 2026-12-23, after a fresh scan of Week 18 from zero (both teams' numbers).
Counts then: 8 working, 12 partial, 115 to do, 16 hard. Only the lines with a date under
`Checked` have been tested by eye.

## Goals and shooting

| Stat | Status | Checked |
|---|---|---|
| Goals, timed | PARTIAL: from saved goal clips and kick-offs; 14 listed, at least 2 false | 2026-12-23 |
| Goal scorer | PARTIAL: suggestion right for 1 or 2 of 8; leads list held the scorer's touch on 3 of 5 | 2026-12-23 |
| Goals by body part (left, right, head, other) | TODO | |
| Goals by situation (open play, corner, free kick, direct free kick, penalty, throw-in, fast break) | TODO | |
| Goals inside / outside the box | TODO | |
| Own goals | HARD | |
| Shots, total | TODO | |
| Shots on target, off target, blocked, hit woodwork | TODO | |
| Shots inside / outside the box, shot map | TODO | |
| Shots by body part and by situation | TODO | |
| Shot distance and angle | TODO | |
| Expected goals (xG) per shot, player, team | TODO | |
| Expected goals on target (xGOT) | HARD: where in the goal the ball went | |
| Big chances, scored, missed | HARD | |
| Shot conversion, shooting accuracy | TODO | |
| Minutes per goal, goals per 90 | TODO | |
| Penalties taken, scored, missed, saved | TODO | |
| Direct free-kick shots and goals | TODO | |
| Headed shots, headed goals | TODO | |
| Winning goal, first goal, equaliser | TODO | |

## Chance creation

| Stat | Status | Checked |
|---|---|---|
| Assists | PARTIAL: shown only as a lead (touch before the finish) | |
| Second assists | TODO | |
| Key passes | TODO | |
| Chances created, open play and set piece | TODO | |
| Big chances created | HARD | |
| Expected assists (xA) | TODO | |
| Shot-creating and goal-creating actions | TODO | |
| Assists by type (through ball, cross, corner, free kick, cutback) | TODO | |
| Goal involvements | TODO | |

## Passing

| Stat | Status | Checked |
|---|---|---|
| Passes attempted, completed, accuracy | WORKING | |
| Passes by direction (forward, backward, left, right) | TODO | |
| Passes by length (short, medium, long), average length | TODO | |
| Long balls attempted and accurate | TODO | |
| Passes by zone (own half, opposition half, final third, into the box) | TODO | |
| Passes into the final third, into the penalty area | TODO | |
| Progressive passes, progressive distance | TODO | |
| Through balls attempted and accurate | TODO | |
| Crosses attempted and accurate, open play and set piece | TODO | |
| Cutbacks | TODO | |
| Switches of play | TODO | |
| Layoffs, flick-ons | TODO | |
| Headed passes | TODO | |
| Chipped and lofted passes | HARD: ball height | |
| Launches | TODO | |
| Passes under pressure | TODO | |
| Pass map per player and team | TODO | |
| Pass network (who to whom, average positions, combinations) | TODO | |
| Passes received, by zone and from whom | TODO | |
| Progressive passes received | TODO | |
| Pass sequences, length, 10+ pass sequences | TODO | |
| Build-up attacks, direct attacks | TODO | |
| Expected pass completion | TODO | |
| Offside passes | HARD | |

## Carrying and dribbling

| Stat | Status | Checked |
|---|---|---|
| Touches | WORKING: about 7 of 8 real in a sample of 8 | 2026-12-23 |
| Touches by zone (own box, thirds, opposition box) | TODO | |
| Carries, carry distance, progressive carries | TODO | |
| Carries into the final third and the box | TODO | |
| Take-ons attempted, successful | TODO | |
| Times tackled during a take-on | TODO | |
| Dispossessed / lost ball | WORKING | |
| Miscontrols, bad touches | TODO | |
| Possession won by third | TODO | |
| Ball retention rate | TODO | |

## Defending

| Stat | Status | Checked |
|---|---|---|
| Tackles | WORKING | |
| Tackles won, success rate | TODO | |
| Tackles by third, where tackles were made | TODO | |
| Last-man tackles | TODO | |
| Interceptions | PARTIAL: count looks too high | |
| Clearances, headed clearances, off the line | TODO | |
| Blocks (shots, passes, crosses) | TODO | |
| Recoveries | TODO | |
| Pressures, successful pressures, by third | TODO | |
| Dribbled past | TODO | |
| Errors leading to a shot or goal | TODO | |
| Defensive actions map, defensive line height | TODO | |

## Duels

| Stat | Status | Checked |
|---|---|---|
| Duels contested, won, lost | PARTIAL: duels are recorded per touch, not totalled or shown | |
| Ground duels won and lost | TODO | |
| Aerial duels won and lost | TODO | |
| Headers | WORKING: from change in the ball's flight | |
| 50/50s | TODO | |
| Duels by zone | TODO | |

## Goalkeeping

| Stat | Status | Checked |
|---|---|---|
| Saves, save percentage | TODO | |
| Saves from inside / outside the box | TODO | |
| Diving saves, saves by type (caught, parried, tipped) | HARD | |
| Goals conceded, clean sheets | TODO | |
| Expected goals faced, goals prevented | TODO | |
| Penalties faced and saved | TODO | |
| Punches, high claims, crosses claimed / not claimed | TODO | |
| Sweeper actions, runs out | TODO | |
| Smothers, pick-ups | HARD | |
| Goal kicks, length, launches | TODO | |
| Throws, throw length | TODO | |
| Keeper passes attempted and completed, long and short | TODO | |

## Set pieces

| Stat | Status | Checked |
|---|---|---|
| Corners taken, won, accurate | TODO | |
| Corner type (inswinging, outswinging, short) | HARD | |
| Free kicks taken, by zone, direct shots | TODO | |
| Throw-ins taken, retained, lost, long throws | TODO | |
| Goal kicks | TODO | |
| Kick-offs | PARTIAL: found, used to spot goals; not shown | |
| Penalties won and conceded | TODO | |
| Set-piece shots and goals, for and against | TODO | |

## Discipline and referee

Marked by hand unless a reliable signal is found. Never guessed.

| Stat | Status | Checked |
|---|---|---|
| Fouls committed, fouls won | HARD | |
| Handballs | HARD | |
| Yellow cards, second yellows, red cards | HARD | |
| Offsides, caught offside, offsides provoked | HARD | |
| Penalties conceded | HARD | |
| Advantage played | HARD | |

## Possession and team

| Stat | Status | Checked |
|---|---|---|
| Share of touches per team | WORKING | |
| Possession percentage, by time and by passes | TODO | |
| Possession by five-minute period and by third | TODO | |
| Field tilt | TODO | |
| Territory | TODO | |
| Passes per defensive action (PPDA) | TODO | |
| High turnovers, shots and goals from them | TODO | |
| Counter-attacks, shots from them | TODO | |
| Ball in play time | PARTIAL: in-play minutes are known, not shown | |
| Team shape, width, depth, defensive line | TODO | |
| Momentum chart | TODO | |
| Expected threat (xT) | TODO | |
| Possession value added per action | TODO | |
| Entries into the final third and the box | TODO | |
| Score, result, scoreline by minute | TODO | |
| Formation and position by phase | PARTIAL: line-up is placed by hand | |

## Physical and positional

Figures for a player cover only the time the follow-cam has him in shot. Report the minutes seen.

| Stat | Status | Checked |
|---|---|---|
| Heat map per player and team | TODO | |
| Average position | TODO | |
| Distance covered, total and per half | TODO | |
| Distance by speed band | TODO | |
| Sprints, top speed | TODO | |
| Accelerations and decelerations | TODO | |
| Time in each third and channel | TODO | |
| Off-ball runs, runs in behind | TODO | |

## Whole-match tracking and bird's-eye replay

Asked for on 2026-12-23: every player followed for the whole game, drawn on a pitch from above,
playable like the 2D match view in old football management games.

Needs a camera that sees the whole pitch. The Veo follow-cam shows only part of it at a time.
Where a player is out of every camera's view, his position is shown as unknown, never invented.

| Stat | Status | Checked |
|---|---|---|
| Pitch position of every player, every frame, whole match | TODO | |
| Pitch position of the ball, with height where two cameras see it | TODO | |
| Each position tied to a named player or shirt number | TODO | |
| Movement trail drawn per player (the literal path run) | TODO | |
| Bird's-eye 2D replay: dots for players and ball, play, pause, scrub, speed | TODO | |
| Replay synced with the video, click a moment to watch it | TODO | |
| Replay overlays: passes, shots, runs, team shape lines | TODO | |
| Share of the match each player's position was actually seen | TODO | |

## Appearance

| Stat | Status | Checked |
|---|---|---|
| Minutes played, started, substituted on / off | TODO | |
| Position played | PARTIAL: entered by hand | |
| Captain, shirt changes | HARD | |
| Per-90 versions of every stat | TODO | |
| Player rating built from the above | TODO | |

## Attribution

| Stat | Status | Checked |
|---|---|---|
| Our team's touches put to a player or shirt number | PARTIAL: 65% of Purple on Week 18 (counted, not checked by eye) | |
| Opposition touches put to a shirt number | PARTIAL: 52% of Red on Week 18, 13 numbers (counted, not checked by eye) | |
| Two players sharing a number told apart | WORKING: Purple 6 on Week 18 | |

## Viewing

| Stat | Status | Checked |
|---|---|---|
| Match stats table, teams and players | WORKING: both teams by shirt number | |
| Pitch maps for any event type, filtered by player, half, period | TODO | |
| Event timeline with video per event | PARTIAL: per saved player | |
| Player comparison, match report, season totals | TODO | |

## Other cameras

On Week 18 all six other recordings line up with the match by sound. They are used only for
close views of a saved player's touches. None feeds tracking or stats yet.

A game may have none. Every stat must work from the match camera alone, with less.
Where a fixed goal camera covers an end, it should lift these from `HARD`: where in the goal
a shot went, save type, corner type, goal-line clearances, and the scorer's shirt number.

# Football clips for Nemo

Use the Football Clips menu to scan recordings, group goals by camera and create extended and goals-only highlights. The menu works with local files and mounted folders, including a NAS mounted under `/mnt`. Processing runs on the workstation. No videos, frames or faces are sent to a service.

## One recording

Right-click a single video and open **Football Clips**. Choose **Highlights** to see the two display options.

| Command | What happens |
| --- | --- |
| **Get goals from this file** | Saves checked goals in `Clips/<filename>/Goals/` and unchecked suggestions in `Clips/<filename>/Goal candidates/`. |
| **Highlights → With score/time** | Review the score and show the recording time of each play. |
| **Highlights → Without score/time** | Export clean footage without any added graphics. Keep the timing file for adding a score later. |
| **Current → Player highlights (Veo)** | Name a player and review suggested touches from a single Veo MP4 in a local browser. |
| **Current → Add score line** | Add a running score and goal times to an existing highlights video using the breakdown beside it. |

**Highlights** uses the [same two edits as a match folder](#create-a-highlights-video). It offers to reuse saved times for the selected recording. For new suggestions, preview the action and tick **Goal** for each finish. Unticked suggestions stay in the extended video as plays. Enter missed goal times separated by commas, such as `00:12:30, 01:02:16`. You can make both edits without exporting clips first.

**Get goals from this file** still lets you tick confirmed goals, add missed times and open the recording. These choices keep confirmed and possible clips separate. Both actions use the saved times for the recording, matching times in `Clips/Goal markers.csv`, or a new scan.

Individual clips go in `Clips/Camera one.MP4/`. Finished highlights go beside the original recording. Their names include the source filename, for example `Camera one.MP4 - Highlights - Extended.mp4`, so separate cameras can each have a reel. At normal speed, each goal includes up to nine seconds before the event and six afterwards. Both actions stay within the selected file, even for a GoPro chapter or a game with other cameras.

### Touchline library and player highlights

Touchline uses React and Next.js for the browser interface and Python for local analysis, video and saved reviews. It requires Node.js 20.9 or newer and npm. After setting up the Python environment in [Install](#install), run these commands from the checkout.

```bash
npm ci --prefix frontend
npm --prefix frontend run dev
```

Open [Touchline](http://127.0.0.1:8765/). The command starts both services on loopback. Nemo uses the same launcher. If the library is already running, the command prints its URL. To open the browser automatically, run `.venv/bin/python veo.py --open`.

Edit the React pages in `frontend/pages/`, shared UI in `frontend/components/` and styles in `frontend/styles/`. Next.js Fast Refresh applies frontend changes as you save. Python changes need a restart after any current analysis finishes. Use `npm --prefix frontend run build` to check the frontend build. The development server chooses a private port for Python and forwards requests to it, including video range requests.

The library opens `/mnt/nas/Videos/Football`. Use `--root /path/to/football` to change the root. Bulletboys, Winchmore Hill, Norsemen and Mayfield each link to their own club folder and recent games. The remaining folders and videos are listed below. Search filters the current folder. Use the breadcrumbs to go back up.

#### Football clips on game and week pages

On the game page, choose **This video**, saved clips or **Folder recordings** above the match photo. Select the edit, set **Score/time** and click **Create highlights**.

| Edit | What gets saved |
| --- | --- |
| **General highlights** | One extended video with goals and other retained plays such as saves and chances. |
| **Goals only** | One video with confirmed goals and their replays. Other plays stay in the saved timings for later. |
| **Both** (default) | Both edits when they differ. Identical edits are saved once. |

To include chances when the saved clips contain only goals, choose **This video** or **Folder recordings** and scan again. Tick the finishes in the review. Unticked plays can still appear in general highlights.

**Generate goal clips** uses the current video. **Group all goals in folder** uses all camera angles in its folder. Use **Add score/time** to choose an existing edit. If you already opened a recognised clean edit, this button goes straight to its score review.

Use the buttons above **Videos** for the whole folder, even when search filters the list. **Generate clips** exports individual goals, action and reactions. **Group all goals** groups the camera angles for each goal. **Highlights** offers **With score/time** and **Without score/time**. When the week already has grouped or numbered goal clips the menu names that source and builds from the saved clips without scanning the originals.

Right-click a video or use its **Clips** button to export individual goals, make either highlights version from just that recording, or open player highlights. A goal count links to the exported clips. Select **Add score/time to this video** for an existing edit. A clean export with a saved `.score.json` also has an **Add score/time** button in the row. Keep that file beside the video to reuse the goal times. Older edits may need you to enter them. The scored copy is a separate file.

The buttons open the same review, cancel and overwrite dialogs as Nemo on the local desktop. The page shows progress and refreshes after the job finishes. Older numbered exports such as `1 00-32-53 - Goal.mp4` give the recording clock but lack the precise frame within the cut. For those, the renderer estimates the finish nine seconds into the cut and checks two seconds later if the first check finds the goal off camera. Saved camera reports take precedence.

#### Other camera angles for a touch

**Group all goals in folder** saves how each camera lines up with the others in `Clips/Camera timings.csv`. Player highlights uses that file to link each touch to the other recordings in the folder. A camera is linked only when it shows the ball at a player who fills at least 10% of the picture height at that moment. On a wide-angle goal camera that is roughly the penalty area, so a view across the pitch is left out. The check does not identify the player.

Click a camera name on a linked touch card to play that view in the main player. Use the thumbnails below the controls to switch cameras at the same match time. Each alternate view covers its own touch's cut, so playback starts at the beginning of that cut if the playhead is outside it. **Match camera** returns to the full passage. The match recording supplies the audio, tracking and cut editor.

Each camera button under the player and on a touch card switches that view on or off. Up to four play together: two or three side by side, four in a two-by-two grid. The **angles** badge switches on the touch's close views beside the match camera. Buttons with a dashed edge are cameras that were recording at that moment but were not picked as a close view; their clip is cut from the original the first time you switch one on. Choose **In reel…** to pick which close views follow the touch in the export. Ticked **In reel** views follow the touch in the exported reel, which requires re-encoding. Switching cameras in the player leaves those choices alone. Scans link new touches automatically. Choose **Find other angles** for touches you marked yourself or after grouping the goals again.

#### Folder progress

Click the bar below a folder name to set **Started** or **Finished**. Choose **Not started** to clear the tag. The totals count the folders currently shown. Click the folder name to open it. These tags are manual and independent of video analysis. They are tied to the library root and the folder's relative path, so moving or renaming a folder changes its lookup key.

To enable tags on a new installation, use a local PostgreSQL server and a role that can create the database. Run the following once from the checkout.

```bash
createdb -h 127.0.0.1 touchline
psql -h 127.0.0.1 -d touchline -v ON_ERROR_STOP=1 -f touchline.sql
```

The Python service uses the local PostgreSQL account, defaulting to the OS username. For password authentication add the matching line `127.0.0.1:5432:touchline:USERNAME:PASSWORD` to the service user's `~/.pgpass` and set permissions with `chmod 600 ~/.pgpass`. If PostgreSQL is unavailable, folders and videos remain accessible. Refresh the library once the database is back.

#### Game analysis

Click the match photo to play the recording across the game page. Drag the timeline, use the left and right arrow keys to move five seconds, or enter a time such as `1:20:15` in the clock and press Enter. Space plays or pauses. **Close player** or Escape returns to the overview. Reopening the player on the same page resumes where you stopped. If a playback copy is missing, Touchline prepares it locally without starting shirt or pitch analysis.

In the match viewer and both editors, double-click or double-tap the left half of the picture to rewind five seconds, or the right half to skip ahead. Each extra quick tap on the same side adds another five seconds. The counter shows the total. Skipping outside a player clip returns to the full match and leaves the saved cut unchanged.

Opening a new video starts local game analysis. You can leave the page while it runs. Open **Recent games** to see progress or **Resume** to reuse completed stages and cached pitch minutes. Games share a single processing queue. The time estimate starts from file size, duration and available runtime, then adjusts to measured speed. Waiting for another game is additional time.

The library can open MP4, MOV, AVI, MPG, WMV and other FFmpeg-readable video formats. It copies compatible H.264 video or creates a local H.264 playback copy for other codecs. The recording stays untouched. The Nemo **Player highlights (Veo)** action opens the game page for the selected file. An explicit file outside the library retains the single-recording Veo watermark check.

**Game analysis** samples the first five minutes of a new recording and pauses before scanning the rest. Under **Team to scan**, choose **Purple**, **Red** or **Both teams**, then click **Continue analysis**. The pictures are examples from the opening minutes. You can still choose a kit if it was out of shot. Recordings of five minutes or less go straight through.

Touchline remembers the selection for each game. **Change team** reuses saved analysis and scans any missing shirts. Saved players, cuts and reviews stay in place. A one-team scan skips opposition numbers and leaves clear opponents out of player comparisons. The pitch detector still covers the whole frame to find players and the ball. If your kit is outside the two supported colours, choose **Both teams** and add player views manually.

Select a suggested shirt to check the picture, correct the number and name the player. **Save player** keeps you on the game page to name more shirts. **Save and open** takes you to the player editor. Both save the pictured back view to the profile. Use **New player** to add someone manually.

You can add players while Touchline processes the game. The running job keeps its original player selection. Choose the new players in **Process game** for the next run.

**Find starting XI** ranks up to eleven recurring numbers from one kit during the first 30 minutes after the chosen kick-off. Adjust the suggested minute if there is warm-up footage. The initial estimate uses repeated sightings of the selected team or teams. This is a shortlist to verify. It can include early substitutes and miss keepers, small or hidden digits, and players out of shot. The current number reader targets white digits on purple and red shirts. Other kits can be tracked using manually saved views. Individual touch scans are separate from the game analysis estimate.

If two teammates wearing the same number appear together repeatedly with clearly different head or hair brightness, Touchline can show two portraits for that number. Open each portrait to save a separate profile. Add an optional position such as **CB** or **CF** to label the portraits for this match. Each profile has its own sightings, reviews and reel. The search uses clear sightings and your saved views as starting points and skips uncertain contacts. Shadows, raised arms or other players can still cause mistakes.

Use the bin on a player card or beside the rename button in the editor to **Remove player** from this game. Open **Removed players** on the game page and choose **Restore** to bring the profile back with its touch reviews and cuts. Removal is local to this recording on this computer. The saved views beside the recording and exported videos stay on disk.

When you first open a player with a saved view in an analysed game, Touchline checks for possible touches automatically unless you opted them out in **Process game**. **Touch review** shows progress and lists candidates under **To review**. Only clips you include go into the reel. Reopening the player uses the saved results. If you stop the scan or change the views, use **Scan full match** to run it again.

#### Process game

On the game page, click **Process game**. Tick **Highlights**, **Stats** or both for each saved player. Click either column heading to select or clear everyone eligible. The dialog shows how many players need a new scan. You can queue the selection while the game analysis is running after choosing a team.

Pitch and shirt detection run once for the recording. Each additional player needs their own search and tracking. Both options share that search. Repeat runs reuse completed scans and unchanged possession checks. Selecting another team or improving the player views may reveal more touches. Use **Scan full match** in the editor to repeat a player's search.

* **Highlights** prepares possible touches for review. The optional reel export uses only touches already marked **Included**. Rendering video takes additional time.
* **Stats** checks the next few seconds of each tracked contact for control by a teammate or opponent and nearby challenges. **View stats** opens the events from that game. The estimates can miss plays and mistake a clearance, a shot or a deflection for a pass. Pass accuracy uses only plays tagged as passes, including assists. The match camera cannot reliably capture every contact.
* Use the time buttons to review a moment. Play an available synced angle, correct the action and duel, tag the foot or header, and click the pitch to add a location to the touch heatmap. **Confirm** counts the event under **Confirmed only**. **Exclude** removes it from stats while leaving highlight choices alone. Add missing touches in the player editor. Two touches in the same highlight still count separately.

For an existing local database, rerun `psql -h 127.0.0.1 -d touchline -v ON_ERROR_STOP=1 -f touchline.sql`. PostgreSQL stores per-recording choices, clip details, exported file paths and match totals in `player_processing`. The `player_events` table stores timestamps, evidence, linked camera times and corrections. Player IDs keep teammates with the same number separate. Clearing an option stops future processing for it and preserves previous results. Videos stay on disk.

#### Whole-match tracking

**Process game** now tracks the whole recording once and reuses the result for every selected player. The first run on a recording takes roughly as long as the footage on an 8 GB GPU. Later runs, extra players and changed profiles reuse the saved scan and finish in a minute or two.

The scan samples ten frames a second and saves, for each minute:

* every player with kit colour, an appearance vector and any shirt number read on their back
* ball candidates from a detector trained on amateur sideline footage
* the camera's own movement, so positions in neighbouring frames can be compared

From that, Touchline builds:

* **Player tracklets.** A tracklet ends where two players in the same kit come together, because either could leave under the other's name.
* **One ball path.** The best-supported chain of detections with plausible speed. Gaps of under a second are bridged in a straight line.

When `models/ball-heatmap-v1.onnx` is present, the ball comes from a second pass instead: **Following the ball on every frame**. A small network looks at each frame together with the one before and the one after, lined up by the camera's movement, so a ball shows as the thing that moves on the grass and a spare ball, a cone or the watermark does not. It was trained on this kind of footage from labels made without a person: clean ball flights found by frame differencing, then the network's own steadier detections. The pass reads four stretches of the match at once and saves each minute under `ball-v1` beside the main scan, about an hour for a two-hour recording on an 8 GB GPU. It runs on the CPU too, several times slower. On the ten-minute test passage the older detector's path and this one disagreed by more than 25 pixels on two frames in three where both saw a ball, and a by-eye sample put about seven in eight of the new touches on a real touch against about one in three before. It sees the ball on fewer frames (40% against 77%), because it does not report a ball it is unsure of, and it is weak on a ball lying still.

Three checks follow the path:

* A run of the path that never leaves one player's feet is taken for their boots and dropped. Bright boots are the network's commonest mistake.
* A ball in the air is credited to a player when its velocity changes at their head or body, allowing for gravity. That is how a header that only turns a cross is found.
* For a touch off the feet the ball's width in the picture is measured. Beside a player it is about an eighth of their height. One much wider is in front of them, one much narrower is behind, and the touch is dropped.
* **Identity.** Numbers read during a tracklet anchor it. Anchored tracklets teach what each squad number looks like in this match, so tracklets without a readable number are compared with the whole squad. Two players on screen never share a name, and an unfamiliar teammate stays unnamed. Saved player views count as anchors. Two players sharing a number are separated by their saved views and hair.
* **Involvements.** A player is credited when the ball changes course at their feet or body, stays with them, or leaves them after being hidden. The next involvement decides the outcome: a teammate means a completed pass, an opponent means possession lost, and an opponent taking it at close range is a lost duel.

Every automatic result is saved as **pending** with a contact confidence and an identity confidence. Confirmed and edited events keep their values when the match is processed again. Reviewed, trimmed and deleted touches in the player editor are never replaced.

What it does not do:

* Left and right foot are never guessed. Tag them during review.
* There is no automatic pitch position, heatmap or distance covered. The follow camera pans and zooms, and no reliable pitch calibration exists yet. Place touches on the pitch by hand.
* Other cameras add close views to a touch. They are not yet scanned for extra touches, goals or scorers.
* Goal moments are found in two ways. A numbered goal clip in `Clips`, such as `01 00-35-24 - Goal.mp4`, or a time ticked **Goal** in the recording's review marks a known goal. A kick-off no clip explains adds one more, placed in the minute before it: both teams stand on their own side with the ball between them, which a goal kick does not produce. On the test match the kick-offs alone found seven of the ten clipped goals and two more, with no known false alarm. The game page lists the moments.
* The **Match stats** table on the game page counts touches, passes, completed passes, tackles, interceptions and headers for each team, each saved player and each shirt number the tracking can tell apart while the ball is in play. They are estimates that nobody has checked. A touch that could not be put to a player counts for the team only, and the note under the table says how many could.
* Under each goal that has no scorer yet, the **Goals** panel lists the last touches seen in its clip. Click one to watch it and, when it belongs to a saved player, **Scorer** names them. These are leads: the list is what the tracking saw, not a claim about who scored.
* No goal, shot or assist is put against a player automatically. The suggested scorer was right for one goal in four on the test match, because the finishing touch is often the one the tracking misses, and a saved clip does not say when in its 25 seconds the ball went in.
* The **Goals** panel on the game page lists every goal moment. Click its time to watch it, then choose the **Scorer** and, if there was one, the **Assist**. A named goal is stored as confirmed on that player's nearest touch in the clip, or on a new touch at the goal when the tracking missed them, and it stays when the match is processed again. **Another teammate** and **Opposition** record a goal that belongs to nobody with a profile.
* A touch inside the later part of a saved goal clip is tagged **Goal** on its card and, unless you set its cut yourself, runs to the end of that clip.

When the match folder has no `Clips/Camera timings.csv`, **Process game** lines the other recordings in the folder up with the match recording by their sound. That takes a few minutes once per match and is saved under `~/.cache/nemo-football-goals/matches`. Each touch is then checked against every camera covering that moment, about five seconds a touch for six 4K cameras on a NAS.

The folder page shows a folder's match as one **Game** entry that lists the videos in it: the match recording, its cameras and exports made from it. Touchline fills the list as well as it can. Before anything has been lined up, every video in the folder is assumed to be the same match, and the match recording is the one already opened as a game or, failing that, the one not named after a camera position. Once the game has been processed, only videos that line up with it by sound or in the camera report stay in. Drag a video out of the entry, or choose **Take out**, to make it a game of its own with its own **Analyse** link; drag one in, or choose **Add to game**, to include it. Your choice is kept in `~/.local/state/nemo-football-goals/veo/folder-games.json`, and a video taken out is no longer used as a camera of that game.

The ball detector is downloaded once to `~/.cache/nemo-football-goals/models` (45 MB, AGPL-3.0 weights from `acatorcini/yolov9-soccer-ball`, run with ONNX Runtime). Without it the general detector is used and far fewer touches are found. The appearance model in `models/` is OSNet x0.25 (MIT).

A scan is about 300 MB for a two-hour recording. To keep scans on a larger local drive, create `~/.config/nemo-football-goals/touchline.json`:

```json
{"match_cache": "/mnt/cache/touchline"}
```

`TOUCHLINE_MATCH_CACHE` overrides the file. Original recordings are only read.

PostgreSQL also stores the shared result: `match_analysis` holds one summary per recording and `match_events` every involvement, named or not. `player_events` gains `confidence`, `identity` and `source`, and `player_processing.tracking` records when each player was on screen.

#### Find a player across the match

Click the video to play or pause. To pick a shirt, show the match camera on its own and turn on **Select player** above **Track here**. Turn the switch off to clear the selection and return to click-to-play. Double-click seeking works in both modes.

Choose **New player** or select an existing name. With **Select player** on, click the shirt, then choose **+ Add view**. Enter the shirt number, pick **Back**, **Front** or **Side** and choose **Save view**. Start with a clear back showing the digits. Add other angles, ideally from different passages. The typed number labels the profile. The search compares the printed digits in clear back views and uses kit, head and boot colours when the number is obscured.

Open the profile to inspect saved views, jump to their original times or remove a mistaken reference with **×**. Touchline saves the profile and cropped PNGs under `Touchline/<recording filename>/<player folder>/` next to the original video. Anyone with access to that folder can see the images. Copy this directory with the unchanged recording to reuse the views on another computer. Review decisions stay on the original computer.

Choose **Scan full match** after changing views. The first pass checks keyframes across the pitch and caches each minute for reuse by other players. The second follows likely appearances at six frames per second for up to four seconds either side and checks the player again near ball contact. You can stop and rerun the search. Existing reviews, trims and deleted touches are preserved.

Browse **Match sightings** in time order or use **Nearest sighting** to jump from the playhead. An amber box with a question mark indicates a possible match. Use **Mark touch** for a pass, chance or other moment the ball detector missed. New suggestions appear under **To review**. A distant player, a brief touch between samples or a player out of shot can still be missed. Check each suggestion before including it.

#### Follow individual passages and build a reel

1. Choose **New player**, name them, then pause on a clear back view. Turn on **Select player**, click their shirt and choose **Track here**. This follows one passage for up to 24 seconds either side. On the first clear number it also searches keyframes across the recording. The first search can take a few minutes.
2. Click a thumbnail under **Similar shirts** to inspect a possible return. Use **Track here** to follow it or **Use as reference** to replace the shirt sample. If it is another player, click the red **×** on the thumbnail or **Wrong shirt** beside the reference. Future scans skip that sighting for this player. **Undo last** brings it back, or open **Removed** to restore a particular shirt. Existing touch reviews and cuts stay intact.
3. Use **Scan sightings** to look for touches within 12 seconds of each suggested return. You can stop and resume the scan. A tick on a shirt thumbnail means the software has checked that passage.
4. Click a moment to replay it. The shirt icon takes you back to its reference. Click the tick to include a touch in the reel. Click it again to skip the touch and keep its card and cut. The red **×** deletes the touch and its cut from this player's review. Repeat scans ignore that moment. To add a moment manually, pause at the right time and choose **Mark touch**.
5. Play a review card to select its cut. Choose **Repeat** to loop it. Repeat follows the next card you play and turns off when you seek in the match timeline. **−5** starts the clip five seconds earlier and **+5** ends it five seconds later. Hold the timeline for half a second or choose **Edit cut** to see the filmstrip. Drag either green edge to trim or drag the middle to move the whole cut. The gold marker stays on the original touch. Use the view button to see up to 30 seconds on either side. Hold a drag at either end of the filmstrip to scroll it, up to two minutes from the touch. Edits save automatically. **Reset** restores four seconds before the touch and three after it. Choose **Done** and click the match timeline to return to normal seeking.
6. **Export reel** joins included moments in chronological order under `Clips/Player highlights/` with a JSON file of source times. It extends the saved cuts to keyframes and combines overlaps. The reel uses full-frame video without player outlines. Video is stream-copied and incompatible audio is converted to AAC once in the playback cache.

**Touch review** groups overlapping cuts into one clip, from the earliest start to the latest end. Select the picture to play the whole passage. Each time below it opens that touch’s trim controls. The tick and delete buttons apply to their own row. Trimming two cuts apart separates their cards. Filtering by **Included** shows just the footage selected for the reel.

**Download clip** saves a single MP4 through your browser. Use the download button on a review card to save its full time range, or select a touch and use the button below the video to save just that touch. With no clip selected, the button below the video uses the playhead. Your review choices and previous exports stay unchanged.

Clip filenames include the club, season year, game, player name, shirt number, recording time and action when available. For example, a goal clip might be named `winchmore_hill-2022-w18-old-tiffinians-centre-forward-no6-01-06-19-goal.mp4`. The time follows the selected touch or playhead, even if you scrub the preview. **Action** uses the Touch review badge, **Touch** for unclassified touches or **Clip** for a playhead cut. Edit it before downloading to change just the filename. This leaves the player's stats unchanged.

Keep the tab open while Touchline prepares the clip. The dialog shows rendering and download progress separately. If the connection drops, Touchline retries the interrupted part of the file. The server removes the temporary MP4 when the browser receives it or three minutes after rendering finishes.

The **Zoom** slider runs from **Full frame** to **+400%** (5×). The preview shows the chosen framing. Zoom follows the tracked player, holding the last known framing outside the track. With no tracking, zoom centres on your click or the middle of the picture. **Show player box and name** draws the label while the player is tracked. With only the match camera selected, full frame with the box off and original colour copies the video to nearby keyframes. Zooming, changing colour or drawing the box renders only the requested section and keeps the audio.

**Download clip** and the selected card's download shortcut save the cameras visible in the player, in the same order. You can download a single alternate camera or up to four views together, even with **Match camera** switched off. The download preview and MP4 show two cameras side by side and three or four in a 2×2 grid. With three cameras the bottom-right space stays black. The MP4 uses match audio and fits within 3840 × 2160. Alternate views use the same cached footage as the player.

Click a view in the download preview to edit its **Before**, **After**, **Zoom** and **Show player box and name** settings. The green outline marks the view you are editing. For an alternate camera, tick the box and click the player's shirt in that view to track them just for this download. The MP4 runs from the earliest start to the latest end. Shorter views hold their first or last frame to keep the action synchronised. These edits leave the saved cuts, other cards and **Export reel** unchanged.

After zooming in, drag the picture with a mouse or finger to frame the action. The chosen crop stays fixed for that camera throughout the download. **Reset framing** restores automatic centring or player following at the current zoom. **Full frame** clears the crop.

Under **Colour**, try **Match day** for extra contrast, **Overcast** for a brighter, warmer picture or **Floodlights** for dark footage with a yellow cast. **Adjust** controls strength, brightness, contrast, saturation, warmth and sharpness. **Show original** temporarily removes the colour changes for the selected camera. Select **Show edits** to return to the export preview, or choose **Original** in the menu to clear that camera's edits. The controls affect only this download. Player boxes and names keep their original colours.

**Load LUT** accepts a local 3D `.cube` file up to 16 MB with a grid size from 2 to 65 per axis and an input range of 0 to 1. Touchline converts the table to 8-bit RGB for the local renderer. The table is applied before manual adjustments. **Strength** blends the result with the original picture.

Number matching compares the shape of white digits on red or purple shirts, tuned to the Week 18 trial. It does not read every jersey. While a player is visible, motion, shirt colour and changes in size carry most weight. Boot colour, the top of the head and box proportions are weaker clues.

When two players are close matches, the tracker can compare visible skin above the collar. It needs three consistent readings in the first five tracked frames and a clear difference between the two players. This pilot uses white shorts to check the lighting. The comparison only adjusts confidence during one continuous sighting. It runs locally and discards the readings after tracking. If two overlapping players merge into one taller detection, tracking stops. Click the player again when they separate.

Ball proximity can be ambiguous in a tackle. The tracker can miss headers, obscured touches and players returning with their backs hidden. Review suggestions before export.

While it runs, Touchline restarts its own process within a few seconds of a change to its Python files, once no scan, render or Football Clips window is running. Pages reload through Next.js as before. Set `TOUCHLINE_NO_RELOAD=1` to switch the restart off.

The page is served on `127.0.0.1` only. Reopening the same file reuses its running server. For a terminal session run `.venv/bin/python veo.py --open /path/to/match.mp4` and use Ctrl+C to stop the server. Reviews and tracks are saved under `$XDG_STATE_HOME/nemo-football-goals/veo/`. The browser copy, number index, cropped detections and ball checks are under `$XDG_CACHE_HOME/nemo-football-goals/veo/<recording-id>/` and can be removed after stopping the server. Allow space for a browser copy plus about 1 GB for a two-hour match with one keyframe per second. The standard installation runs on the CPU. Set `VEO_CPU=1` to bypass an optional cached GPU runtime.

### Slow-motion cameras

Football Clips recognises names such as `Slow_Mo`, `Slo-Mo` and `Slow motion` in the filename or its parent folder. It also checks for a recorded capture rate at least 1.5 times the playback frame rate. Ordinary 50 or 60 fps recordings keep the normal timing.

For slow motion the default cut starts **3.5 seconds before the finish** and ends **1.5 seconds after**. A short replay uses 2.5 seconds before and one second after. These are seconds on the recording’s own clock. Playback speed stays the same.

On a fixed camera the scanner looks for white posts and a moving ball, then checks the flight more closely to estimate the finish. This works with silent footage. Pans, an obscured ball or a goal outside the picture can lead to missed or incorrect suggestions. In **Get goals from this file**, select a row and click **Preview moment**. Double-click **Recording time** to adjust it, including fractions of a second. Enter missed finishes in **Add goal times**.

To combine a slow-motion angle with a regular camera, use [two shared moments](#shared-match-clock).

## One folder or a season

Right-click a folder or the blank background inside it. Open **Football Clips** and choose **Current** for that folder alone or **Subfolders** for the starting folder and its descendants. Both menus offer the same three commands.

| Command | What happens |
| --- | --- |
| **Run here** | Scans for individual goals, action, reactions and close-ups. Subfolders also offers to gather new clips at the starting folder. |
| **Group all goals** | Aligns overlapping cameras to one match clock and saves one folder per goal. |
| **Highlights** | Reuses grouped clips or takes you through review, then makes extended and goals-only highlights for each match. |

A parent containing videos only in deeper folders gets the Subfolders menu. The menu checks have a short time limit to keep network browsing responsive. The full scans skip hidden directories, symbolic links, generated outputs, paired proxies and Resolve’s CacheClip directory.

**Run here**, **Group all goals** and both **Highlights** options list all input videos. When Highlights reuses existing goal folders, the list shows the saved clips. The Folder column distinguishes files with the same name across goals or matches.

The list follows the active file. A spinner shows the current step, with a percentage during frame scans. A green tick means the file has been processed, even if no events were found. The spinner returns if that file is needed again for matching, export or rendering. A red cross indicates a failure and a dash marks a skipped or cancelled file. Hover over a row for its path and any error details.

![Example scan with completed, failed, active and waiting videos](scan-preview.png)

**Esc** leaves the review open. While editing a table cell, it cancels the current edit. Use **Cancel** or the window close button to stop the run. Completed clips are kept. The final window keeps the list visible alongside the totals. Long recordings can take time. Check available space when running on a season of high-bitrate video.

## Reusing saved moments

When Football Clips finds saved times, it shows the recording or match folder and asks before scanning or exporting. You can decide separately for each match.

- **Reuse saved times** keeps your goal and play choices. If the grouped clips are ready, Highlights uses them directly. Choose **With score/time** or **Without score/time** as usual. Changing the graphics or replays still requires rendering the finished videos.
- **Review times…** lets you adjust a saved list before making highlights. If you saved only timings or a camera clip is missing, reuse opens the review automatically. Clip exports also let you check your goal times. Matching cuts stay in place, and missing cuts are recreated.
- **Scan again** looks for moments in the recordings again. **Cancel** at the prompt leaves your saved work untouched.

Match reviews are saved locally against the original recordings. Football Clips can also recover times from the match’s `Clips/Goal markers.csv` and `Camera timings.csv`. A single-file action uses that camera’s own times. **Run here** remembers its action, reaction and close-up cuts too. If only goal and play times are available, choose **Scan again** to find the other kinds of clips.

## Filtering unrelated footage

Football Clips checks each proposed clip locally before writing video. It samples up to five frames around the marker and across the cut, including recordings split across camera files. A mixed recording can still produce clips where the game is visible. A retained clip keeps its original lead-in and ending.

**No football detected** means that the scene check could not find a match in the cut.

**No play visible at goal time** means the scene passed but the camera missed the action around the marker. For goals and goal candidates, the tool checks from 1.2 seconds before the marker to 0.8 seconds after it. In a close view it looks for a moving ball. A pass that left a fixed half-pitch camera several seconds earlier and a keeper waiting alone are insufficient. In distant views it can also use repeated movement by several players. In overhead shots it checks for a small moving ball or a change in the shape of a net. Other categories such as reactions and face close-ups keep the scene check alone.

The scanner marks a source as **Skipped** if all its proposed clips were rejected. When grouping, `Goal markers.csv` records the reason beside each rejected camera with an empty clip path. The filter leaves original recordings and previous exports in place.

Highlights checks the footage again when using existing goal folders. For a confirmed goal on the main camera at normal speed, a second check can look from 2.2 seconds before the marker to 1.2 seconds after it at eight frames per second. This helps catch fast shots without changing the cut. If the main view is rejected, the next suitable angle becomes the main play. Short replays are checked over the seconds that will appear in the video. Goals with no suitable views stay out of the score window and the video.

Visibility is an estimate. A hidden ball or an inaccurate marker can cause a real goal to be skipped. A keeper catching the ball can still pass the visibility check. Only a confirmed goal with a usable view counts towards the score.

## Create a highlights video

Choose **Football Clips → Current → Highlights** in a match folder. You can also run it directly from `Clips` or `Clips/Goals`. For a whole season, choose **Football Clips → Subfolders → Highlights** at the season folder. Choose the display once for the whole run.

The finished videos and their matching score files sit in the match folder alongside `Clips`. Individual camera cuts and timing reports stay inside `Clips`. Future folder scans skip the finished videos. When a match contains goals and other plays, the app saves both edits.

| Video | Contents |
| --- | --- |
| `Highlights - Extended.mp4` | All retained moments in match order, including saves and other chances. |
| `Highlights - Goals only.mp4` | Confirmed goals and their replays. Each finish counts once. |

**With score/time** opens one score review for the confirmed goals in both edits and shows the goal, play and replay labels. The clock uses period time when available, otherwise the recording timestamp. A play or replay keeps the current score.
**Without score/time** adds ` - No score or time` before the extension and skips score review. The picture stays clear of score, clock, goal, play and replay graphics. Keep each matching `.score.json` file to [add a score later](#add-a-score-to-an-existing-video).

When every moment is a goal, the two edits are identical and saved once as `Highlights.mp4` or `Highlights - No score or time.mp4`. If only other plays remain, the app creates just the extended edit without a score. Both display options keep replays and chapter navigation. Choose one replay style for the whole run.

| Choice | Result |
| --- | --- |
| **Selected replays** | The main play followed by up to two short replays. The tool ranks nearby movement around the finish, discounts camera shake and favours the same end of the pitch when labelled cameras score similarly. This is an estimate. |
| **Every angle** | The main play followed by a short replay from every other camera. |
| **Every clip in full** | All clips for one goal play in full before the next goal starts. |

Short replays use up to 3.5 seconds before the goal and 2.5 seconds after at normal speed, or 2.5 seconds before and one second after in slow motion. Every goal and other play opens with a usable Veo or halfway view when available, even when another camera supplies the clock. The app checks camera names, the Veo watermark and midfield markings. For an unrecognised halfway camera, choose it under **First view**. If it misses a play, the next usable camera opens that play. Mixed formats are converted to 1080p at 30 fps with H.264 video and stereo AAC audio. Portrait footage is padded to fit and silent shots keep their timing. Rendering uses local temporary space and checks the final streams and chapters before replacing an existing video.

In **Review shared goal markers**, choose **Review moments…** to preview the play. Tick **Goal** only for finishes. Unticked moments stay in the extended video. **Remove moment** excludes a moment from both edits. Double-click **File time** to adjust it on the shared clock. Use **Add goal** for a missed finish, then **Apply times** to return to the clock settings.

For an unreviewed match, the folder action can recognise short, individually labelled goal clips directly in that match’s `Highlights` folder, such as `15 00-38-27 - Goal.mp4`. A unique sound match locates the excerpt on the main recording, even if its filename time is wrong. The goal label supplies the decision. The estimated finish is editable. Unlabelled detections start unticked. The match score in a folder name never determines which plays count.

When reusing grouped clips, the app reads the **Event** column in `Goal markers.csv` to distinguish goals from other plays. Older recording reviews that marked every suggestion as a goal may need one more confirmation. Without a report, numbered `Goals/Goal 01…` folders are treated as manually confirmed goals. In that case the app assumes the finish is nine seconds into each clip, or halfway through a clip lasting nine seconds or less. To change the saved list or camera timing, use **Group all goals** to update the reports and clips.

### Fine-tune the highlights in Touchline

When **Create highlights** is started from Touchline, the videos are saved as usual and the browser then opens the highlights editor. Each goal or play lists the camera views that passed the football check. Select a view to drag its start and end on the frame strip, or use the −5, −1, +1 and +5 buttons. Up to 20 seconds of footage is available on each side of the automatic cut. Grouped camera clips are limited to their own length. Tick a spare view to add it as a replay, use ↑ to play it earlier, and untick a highlight to leave it out. For a single recording, the other cameras listed in `Clips/Camera timings.csv` are offered as extra views once **Group all goals** has aligned them. **Preview edit** plays the shots in order. **Update video** renders the edit again over the same files and keeps the score for the goals that remain. The saved cuts live under `~/.local/state/nemo-football-goals/edits` and the game page links back to them with **Fine-tune the highlights**. Creating the highlights again from the menu replaces the saved edit.

### Add a score to an existing video

Right-click the **highlights MP4** and choose **Football Clips → Current → Add score line**. Review the starting score and shirt colours, then check the team for each goal. Use **Watch goal** to play that point in the highlights. Select any unknown scorer and use **Change scorer** to choose Home or Away.

Click **Add score line** to save a separate `Highlights - With score and time.mp4` beside the original. For older exports stored inside `Clips`, the new scored video goes in the match folder. The app renders the overlay on the selected edit, copies its AAC audio, keeps the chapters and updates the breakdown with your approved score. It needs neither the original camera files nor another AI scan.

Keep the `.score.json` file with the plain video. It stores the exact goal and replay frames on the 30 fps highlights timeline, the match or recording clock, the starting score, the shirt colours and the scoring teams. If you rename the video, rename the breakdown to match its stem too. The app checks that the breakdown belongs to the selected edit before applying it.

For older highlights without a breakdown, check the estimated goal times from the chapters. If the video has no goal chapters, enter the goal times in the highlights, separated by commas. Older chapters lack exact replay boundaries. Each confirmed goal counts once. The first successful export saves a breakdown for next time.

### Add a running score

Choose **Highlights → With score/time** to open **Highlights scoreline** with a suggested score for each goal. Click **Create highlights** to accept the estimates together.

The tool checks for visible play before loading saved scores. **Ball** indicates ball movement near the goal marker. **Players** indicates the direction estimated from several players moving into the finish. The arrow shows the attack direction in the camera view. Earlier frames help estimate shirt colours and team positions. A camera pan or a camera on the opposite side of the pitch can affect the estimate.

- The team defending the left end and attacking right at the start is called **Home**. The other team is **Away**. The tool reverses direction for marked second halves. Unlabelled recordings use the starting convention throughout. Official home and away names cannot be established from direction alone.
- **Swap teams** reverses Home and Away across the match, including the colours and starting score. The small arrow between the colour swatches swaps only the colours. You can also sample a shirt in the preview with a left click for Home or a right click for Away.
- Use **Watch goal** to check a play and **Change scorer** to correct it. The default starting score is 0–0. If any direction is **Unclear**, you can still **Create without score** and keep all the goals.
- The score changes once at the marker and stays updated throughout the replays. The app remembers the approved scoreline locally for the same recording and goals.

![Example showing 0–0 before the goal, 1–0 after it and on the replay, then 1–1](scoreline-preview.png)

## One folder per goal

**You can use just the footage you have.** One goal camera, consecutive parts of a recording, a silent drone and short clips all work without a full-match video or a visible kick-off.

1. Put the recordings for one game together. Choose **Football Clips → Current → Group all goals** or use **Subfolders** for a season. The first scan can take several minutes over a NAS. The scanner caches measurements on this computer.
2. Check the automatically selected recording and kick-offs in **Review shared goal markers**. **Change clock…** selects another reference. Choose **Review moments…** to preview, tick goals, remove false alarms, correct times or add a missed goal. **First view** chooses the opening angle independently of the clock.
3. Select **Export angle folders** to save clips, or **Save timings only** for CSV reports. Unchecked moments go to `Goal candidates`. A later **Highlights** run reuses these groups.

The scanner checks movement, impacts, reactions and, for overhead footage, visible nets. These are suggestions. A camera bump can look like a goal. The scanner uses imported reviews or saved single-file choices where available.

**Cameras synced** means the recordings in this folder share a timeline. The count includes every matched camera. **Current** compares only videos directly in the selected match folder. **Subfolders** repeats the comparison separately in each folder.

Shared sounds help find where the same play occurs in each recording. Cameras can start at different times, and a merged recording may have gaps. Kick-offs set the start of each half on the [match clock](#shared-match-clock). A sound match alone cannot confirm a goal.

When grouping a season, review each folder separately. Each game gets its own `Clips` folder. **Skip folder** advances without saving changes. **Cancel run** keeps completed exports. **Replace All** or **Skip All** applies to the remaining conflicts across the run.

### Shared match clock

The folder actions use one shared clock by default. The app prefers a full recording with sound, favouring Veo or another halfway camera. **Change clock…** lets you choose another recording. Existing clock choices reopen automatically.

The clock only covers times within the reference recording. **Review by recording…** lets you work with unmatched footage or events outside that range. In that mode, consecutive GoPro or `FILE`/`FI` chapters stay together across file boundaries. **Use one shared clock…** returns to the shared editor.

If the recording shows midfield, the tool can suggest kick-offs from whistles and restarts. **Kick-offs** can stay blank. Verify the **Goals** and **Possible** times against the chosen clock. In Highlights, **Possible** is called **Other plays**. Enter comma-separated times such as `00:15:55.0, 00:41:53.0`. The following example uses period times.

```text
Clips/
  Camera timings.csv
  Goal markers.csv
  Goals/
    Goal 01 - 1H 03m25s/
      Halfway.mp4
      Right Left.mp4
      Veo.mp4
  Goal candidates/
    Goal candidate 01 - 2H 08m13s/
      Halfway.mp4
      Veo.mp4
```

**Camera timings.csv** gives the local kick-offs and estimated matching ranges for each source. Files with the same frame count, dimensions, similar length and matching encoded video samples share a single clip. The report lists both files. **Goal markers.csv** maps each event to each distinct view, its local time, export status and clip path. The tool writes this report when there are events. The default cut is up to 15 seconds at normal speed or five seconds in [slow motion](#slow-motion-cameras). The tool keeps camera angles that pass the [football check](#filtering-unrelated-footage).

**Not covered** means the marker is outside the matched sections or ambiguous. **Unmatched** means there is no reliable alignment for that file. A camera may miss a kick-off and still cover later goals. For a silent drone or other continuous recording, double-click **Manual sync**, enter a shared moment such as `00:01:15 = 00:09:30` (camera time first, then reference time), and press Enter. One pair sets a fixed offset. Clear it to restore automatic matching.

For slow motion, choose a normal-speed recording as the reference. The app skips automatic sound matching for recognised slow-motion cameras. In **Manual sync**, enter two moments that you can identify in both recordings, preferably far apart. For example, `01:00=00:30, 05:00=02:30` maps one minute on the slow camera to 30 seconds on the reference and five minutes to two minutes 30 seconds. Enter the pairs in increasing order. This assumes the speed stays constant between and beyond those moments.

The desktop remembers your review for the same set of files. See the [command line](REVIEW.md#automatic-camera-alignment) for repeatable runs.

## What the two Run actions save

Each video folder gets its own `Clips` folder. An existing lowercase `clips` folder also works. Each detected event is a separate video. Names include a sequence number and recording time. Matching GoPro and FILE/FI chapters share a timeline. Independent files and different cameras are scanned separately.

| Folder | What the scanner saw |
| --- | --- |
| `Goal candidates` | A ball moving into the goal in slow motion, net movement seen from above, strong frame shake with movement or an impact, or a combination of a reaction, action and impact. Also includes plays marked Possible. |
| `Reactions` | A sustained rise in the audio frequencies used by voices. |
| `Action` | Other strong changes in local movement or sound. |
| `Face close-ups` | A large face visible in repeated samples. The clip includes about two seconds on each side. |
| `Goals` | Plays explicitly marked Goal in a saved review. Existing flat goal files are recognised too. |

Automatic labels are suggestions for editing. A save, practice shot, moving camera or post impact can produce a false hit. A distant or quiet goal may be missed. There is no player identification or face matching. Close-ups use a local YuNet detector at five samples per second on ground cameras, with an approximate minimum face height of 12% of the analysis frame. A moment can produce both an action clip and a close-up.

The scanner ranks up to 36 action moments per recording, with at least ten seconds between those hits. Face detection runs separately on the same decoded frames. The tool uses compatible LRV files to speed up analysis and takes exports from the originals. Every new MP4 is checked for a usable starting keyframe before it is saved.

A cut that starts between keyframes needs re-encoding to keep the requested start time. Football Clips uses the original dimensions and frame timing where supported. On NVIDIA systems it can use hardware encoding for 8-bit HEVC footage. The software encoder uses H.264. Cuts spanning chapters and incompatible inputs use the 720p fallback.

**Run here** keeps the encoding settings consistent for cuts from the same recording in the same category. This lets **Merge** join clips even when only some cuts start on keyframes. Clips from different cameras may still have incompatible settings. If Merge reports an unusable keyframe on older exports, rerun **Run here** and choose **Replace** for the affected clips.

## Drone footage

The two Run actions detect the words `Drone` and `Aerial` in folder or file names. They also recognise silent recordings with names beginning with `DJI_`. For a renamed video, put it in a folder called `Drone` or use `--mode drone` from the [review guide](REVIEW.md#overhead-goals).

The overhead scanner looks for two bright nets at opposite ends of a green pitch and measures how each net bends relative to its usual shape. The pitch can run left to right or top to bottom. It works best when the drone hovers above the whole field. It samples original video, typically two to four frames per second, and checks the same frames for face close-ups. No microphone is required.

Nemo saves automatic matches under `Clips/Goal candidates`. A ball hitting the side netting or someone retrieving it can also move the net. Check the ball, the players and any subsequent restart before counting a goal. A brief impact, slack or dark net, oblique angle or camera turn can hide a finish. The result window flags recordings with no stable view of the nets. Use the original video for those sections or specify a single goal region in the review tool.

## Existing files

**Replace** and **Skip** apply to one file. **Replace All** and **Skip All** apply to the remaining collisions in the current stage. Export and collection have separate choices. A new export is checked before replacing the old file. If a target changes during the operation, the tool stops that replacement. The original recordings are always left in place.

## Collecting a season

At the end of a recursive run, **Keep in place** leaves exports in their match folders. **Move clips** gathers only files created or replaced in that run. Skipped files, older clips and unrelated videos stay where they are.

Check the suggested club, season and game before moving. Double-click a value to correct it and press Enter. The tool looks above the clicked folder for context. It recognises numeric seasons such as `1011` and `2022`, skips structural folders such as `Weeks`, and uses the source name when a season folder contains recordings directly.

For example, right-clicking the Football folder can produce these paths.

```text
Clips/
  Mayfield/1011/Week 14/Face close-ups/
    Mayfield - 1011 - Week 14 - Face close-up 01 - 00-00-13.2.mp4
  Winchmore_Hill/2022/Week_9_3_2_Cup_Away/Goal candidates/
    Winchmore Hill - 2022 - Week 9 3 2 Cup Away - Goal candidate 01 - 00-00-11.4.mp4
  origins.txt
```

`Clips/origins.txt` is an append-only tab-separated text file. It records UTC time, original clip path, collected path, source recording, and cut start and length in seconds. Moving or Replacing entries record intent. Moved entries record success. Multi-chapter clips get one line per source. Review the paths before sharing this file. Cross-filesystem moves verify the new copy before deleting the temporary match-folder export.

## Install

Requires Nemo, Python 3.10 or newer, FFmpeg with libx264, drawtext and loudnorm, FFprobe and GTK 3 via the system Python. On Debian-based systems the relevant packages are `nemo`, `python3-venv`, `python3-gi`, `gir1.2-gtk-3.0` and `ffmpeg`.

From this checkout run the following.

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python install.py
```

For the Touchline library and player editor, also run `npm ci --prefix frontend` with Node.js 20.9 or newer. The other Nemo actions work independently of Node.js.

Nemo monitors the user actions folder. Reopen the context menu after installation. The installer writes the action definitions and a launcher under `$XDG_DATA_HOME/nemo/actions`, normally `~/.local/share/nemo/actions`. It registers the **Football Clips** submenu in `$XDG_CONFIG_HOME/nemo/actions-tree.json`, normally `~/.config/nemo/actions-tree.json`. The launcher points at this checkout and its Python interpreter. Reinstall after moving it. Use `python3 install.py --uninstall` to remove the submenu and its launcher and actions.

## Decisions and tests

For manual decisions, camera synchronisation, scoreboard crops and a highlights reel, see [the review guide](REVIEW.md). Place the exported `decisions.csv` in the match folder or its `Goal Review` subfolder when the review covers the same direct recordings in the same timeline order. To associate an existing report without writing to the video folder, use the following command. It checks the paths and timeline order in `sources.csv` before saving a copy of `decisions.csv` in the user's local state directory.

```bash
.venv/bin/python batch.py import-review "/path/to/match" "/path/to/report"
.venv/bin/python -m unittest -v
```

Cached measurements and face detection times are in `$XDG_CACHE_HOME/nemo-football-goals`. Imported decisions are in `$XDG_STATE_HOME/nemo-football-goals`. The defaults are under `~/.cache` and `~/.local/state`. Cache files can be removed between runs. Tests use temporary video folders and require no NAS.

The bundled [YuNet model](https://github.com/opencv/opencv_zoo/tree/main/models/face_detection_yunet) is distributed under its [MIT licence](models/LICENSE).

The football check uses the local [Xenova ONNX conversion of OpenAI CLIP ViT-B/32](https://huggingface.co/Xenova/clip-vit-base-patch32) under the [MIT licence](models/CLIP-LICENSE). The checkout includes `onnx/vision_model_quantized.onnx` from [this revision](https://huggingface.co/Xenova/clip-vit-base-patch32/tree/6b7c523703ae26e39be4b03774966f8571c7f523) and precomputed descriptions in `models/football_labels.npz`. To rebuild the descriptions, run `models/build_football_labels.py` from a directory containing that revision’s `tokenizer.json` and `onnx/text_model_quantized.onnx` flattened to `text_model_quantized.onnx`, with `tokenizers==0.21.4` installed. Normal use requires no text model or network connection.

The direction and shirt estimates use the bundled [OpenCV YOLOX model](https://huggingface.co/opencv/object_detection_yolox/tree/78c368f74ce73ee28fc7a1be418a598c71b58b52) under [Apache 2.0](models/YOLOX-LICENSE). Detection runs locally on the CPU.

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

**Highlights** uses the [same two edits as a match folder](#create-a-highlights-video). It reuses your saved choices. For new suggestions, preview the action and tick **Goal** for each finish. Unticked suggestions stay in the extended video as plays. Enter missed goal times separated by commas, such as `00:12:30, 01:02:16`. You can make both edits without exporting clips first.

**Get goals from this file** still lets you tick confirmed goals, add missed times and open the recording. These choices keep confirmed and possible clips separate. Both actions use the saved times for the recording, matching times in `Clips/Goal markers.csv`, or a new scan.

Individual clips go in `Clips/Camera one.MP4/`. Finished highlights go beside the original recording. Their names include the source filename, for example `Camera one.MP4 - Highlights - Extended.mp4`, so separate cameras can each have a reel. At normal speed, each goal includes up to nine seconds before the event and six afterwards. Both actions stay within the selected file, even for a GoPro chapter or a game with other cameras.

### Veo player highlights

Choose **Football Clips → Current → Player highlights (Veo)** on one MP4. The launcher checks for the Veo watermark before starting. This pilot accepts H.264 recordings with the lower-right watermark. A cropped or differently branded recording may fail that check. The action never searches other cameras or folders.

1. Choose **New player**, name them, then pause on a clear back view. Click their shirt and choose **Track here**. This follows one passage for up to 24 seconds either side. On the first clear number it also searches keyframes across the recording. The first search can take a few minutes.
2. Click a thumbnail under **Similar shirts** to inspect a possible return. Use **Track here** to follow it or **Use as reference** to replace the shirt sample. The existing touch list stays intact.
3. Use **Scan sightings** to look for touches within 12 seconds of each suggested return. You can stop and resume the scan. A tick on a shirt thumbnail means the software has checked that passage.
4. Click a moment to replay it. The shirt icon takes you back to its reference. Include a moment with the tick or skip it with the cross. To add a missed moment, pause at the right time and choose **Mark touch**.
5. Play a review card to select its cut. **−5** starts it five seconds earlier and **+5** ends it five seconds later. Hold the timeline for half a second or choose **Edit cut** to see the filmstrip. Drag either green edge to trim or drag the middle to move the whole cut. The gold marker stays on the original touch. Use the view button to see up to 30 seconds on either side. Edits save automatically. **Reset** restores four seconds before the touch and three after it. Choose **Done** and click the match timeline to return to normal seeking.
6. **Export reel** joins included moments in chronological order under `Clips/Player highlights/` with a JSON file of source times. It extends the saved cuts to keyframes and combines overlaps. The reel uses full-frame video without player outlines. Video is stream-copied and incompatible audio is converted to AAC once in the playback cache.

**Download clip** saves a single MP4 through your browser. Use the download button on any review card, including a skipped touch, or the button below the video. Both use the saved cut for that touch. You can adjust the lead-in and tail from 0 to 30 seconds each for this download. With no touch selected, the button below the video uses the playhead. Your review choices and previous exports stay unchanged.

Choose **Full frame**, **+25%**, **+50%**, **+75%**, **+100%** (2×) or **+150%** (2.5×). The preview shows the chosen framing. Zoom follows the tracked player, holding the last known framing outside the track. With no tracking, zoom centres on your click or the middle of the picture. **Show player box and name** draws the label while the player is tracked. Full frame with the box off copies video to nearby keyframes. Zooming or drawing the box renders only the requested section at the original resolution and keeps the audio.

Number matching compares the shape of white digits on red or purple shirts, tuned to the Week 18 trial. It does not read every jersey. While a player is visible, motion, shirt colour and changes in size carry most weight. Boot colour, the top of the head and box proportions are weaker clues.

When two players are close matches, the tracker can compare visible skin above the collar. It needs three consistent readings in the first five tracked frames and a clear difference between the two players. This pilot uses white shorts to check the lighting. The comparison only adjusts confidence during one continuous sighting. It runs locally and discards the readings after tracking. If two overlapping players merge into one taller detection, tracking stops. Click the player again when they separate.

Ball proximity can be ambiguous in a tackle. The tracker can miss headers, obscured touches and players returning with their backs hidden. Review suggestions before export.

The page is served on `127.0.0.1` only. Reopening the same file reuses its running server. For a terminal session run `.venv/bin/python veo.py --open /path/to/match.mp4` and use Ctrl+C to stop the server. Player records are saved under `$XDG_STATE_HOME/nemo-football-goals/veo/`. The browser copy and number index are under `$XDG_CACHE_HOME/nemo-football-goals/veo/<recording-id>/` and can be removed after stopping the server. Allow roughly one extra recording of disk space. The standard installation runs on the CPU. Set `VEO_CPU=1` to bypass an optional cached GPU runtime.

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

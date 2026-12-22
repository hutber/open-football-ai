# Manual review and synchronised cameras

Start in the checkout with the virtual environment active. This optional command-line tool creates a browser review and allows more control over grouping and thresholds. For desktop scanning and grouping, see [the Nemo actions](README.md).

```bash
source .venv/bin/activate
scanner="$PWD/goal_finder.py"
```

Run it from the folder containing the match. The first pass creates a local review page and keeps unreviewed clips separate from the finished goals.

```bash
cd "/path/to/match"
python "$scanner"
xdg-open "Goal Review/index.html"
```

Mark goals in the review page and use **Export decisions**. Run this from the same match folder with the exported CSV.

```bash
python "$scanner" --labels ~/Downloads/decisions.csv --goals-only
```

This writes one MP4 per **Goal** with visible play at the marker in `./Clips/`, named like `Goal 01 - 00-03-01.2.mp4`. The time is elapsed recording time. A normal-speed cut includes up to nine seconds before the goal and six seconds afterwards. [Slow motion](README.md#slow-motion-cameras) uses 3.5 seconds before and 1.5 seconds after. Each of `--before` and `--after` overrides its side of the cut for all cameras. The script copies compatible streams when the cut starts on a usable keyframe. For cuts between keyframes it re-encodes at the original size and frame timing where possible. Cuts spanning chapters and incompatible formats use a 720p MP4. For synchronised cameras the first view that passes the [football and play visibility checks](README.md#filtering-unrelated-footage) is used. Skipped views in the review page still link to the original recording without generating a preview file.

When run interactively the exporter offers replacement and skip choices. Without a terminal it skips matching exports and stops on a conflicting file. Move older exports aside before renumbering or changing trims. It ignores the `Clips` folder during future directory scans. A normal run with `--labels` also exports the goals and refreshes the review page. Use `--goals-only` to skip the review and reuse decisions directly. When using `--sync-audio`, the script still needs the audio analysis to align the cameras.

By default, `Clips/` and `Goal Review/` go in the current working directory. An explicit `-o /path/to/review` puts the review files and `Clips/` in that dedicated directory. You can pass a single video or a folder of recordings. The tool searches subfolders, recognises consecutive GoPro and FILE/FI chapters, and uses matching LRV copies for analysis when the durations agree. It keeps separate recordings on separate timelines. When a folder contains consecutive clips from just one camera, add `--join` to treat them as continuous in natural filename order. Check the ordering in `sources.csv`. Missing time between files cannot be reconstructed.

## Pick cues for the camera

For ground cameras the script measures action at 10 samples per second. It uses changes across the edges of the frame, local movement, bright objects, short impacts and sustained sound in voice frequencies. A moving scoreboard can provide a further cue. The ranking score is only for ordering the review queue. It cannot decide whether the whole ball crossed a line, detect an offside decision or reliably separate training shots. The method makes no assumptions about player count or pitch size.

| Footage | Options |
| --- | --- |
| Mixed or unknown | The default `--mode auto` recognises drone paths and silent DJI files. Other cameras use the stronger of the net and wide rankings. |
| Overhead pitch | `--mode drone` tracks changes in the shape of visible nets. |
| Camera attached to goal | `--mode net` gives most weight to rapid movement on multiple edges of the image. |
| Wide, handheld or sideline | `--mode wide` favours reactions and local motion. A quiet distant goal can be missed. |
| Fixed wide view | Add `--roi 0,0.25,0.22,0.5 --roi 0.78,0.25,0.22,0.5` to emphasise two areas. Adjust to the actual goals. |
| Broadcast | Add e.g. `--scoreboard 0.08,0.04,0.075,0.04`. Crop tightly around the score digits, excluding the clock. Persistent changes flag moments for review. This does not read the digits. Try `--before 22` for delayed score updates. |
| Known break | Add `--skip 35:20-39:40`. Repeat for each range, using recorded times. |
| Short clips | Try `--before 4 --after 3 --gap 3`. A moment near the end is preserved. |

All area coordinates are fractional left, top, width and height, measured from the displayed top-left corner. They apply to all inputs in that run. For different crops per camera, scan the angles separately. Settings that suit a goal camera may produce false hits from a bumped post or a camera cut. A silent wide view with tiny players gives the scanner very little evidence. Use `--limit 70 --minimum 3` to check more plays, or `--limit 12` for a quicker review. The default maximum is 36 per timeline.

## Overhead goals

Use the following command to review a folder of overhead recordings. The minimum score of 6.5 and ten-second gap match the Nemo actions.

```bash
python "$scanner" --mode drone --minimum 6.5 --gap 10
```

For a single visible goal, specify the region containing its centre. For example, a goal at the left of the frame could use the following settings.

```bash
python "$scanner" flight.mov --mode drone --roi 0,0.30,0.25,0.40
```

With no region supplied the scanner looks for a green pitch and a pair of similarly sized white nets at opposite ends of the picture. For other playing surfaces or monochrome recordings use a region, such as `--roi 0,0,1,1` to consider the entire frame. For each net it compares the back edge to nearby samples, compensates for drift and ignores abrupt changes of position or scale. This works best with bright nets and a steady, near-vertical view. The score ranks visible deformation. It cannot confirm a line crossing. Check the original at each suggested time and look for a centre restart. For an oblique flight try `--mode wide`. A scoreboard crop selects ordinary video analysis in automatic mode. Explicit drone mode and scoreboard analysis cannot be combined.

For supported H.264 and HEVC MOV/MP4 recordings with closely spaced keyframes the scanner reads the indexed pictures directly. Other footage uses sequential decoding. `sources.csv` includes `net_coverage`, the fraction of sampled frames with a stable view, from 0 to 1. Ordinary camera rows leave it blank. Each file needs a short run of stable frames, so check the beginning and end of each recording manually.

Open the full-resolution source to judge small details. To make a separate 720p close-up of a reviewed 4K clip, adjust the top-left pixel coordinates in this example. It takes the leftmost 1280 pixels starting 808 pixels down. FFmpeg keeps any existing output file.

```bash
mkdir -p "Clips/Goal close-ups"
ffmpeg -n -i "Clips/Goals/Goal 01 - 00-00-35.2.mp4" \
  -vf "crop=1280:720:0:808" -map_metadata -1 -c:v libx264 -crf 16 \
  -pix_fmt yuv420p -movflags +faststart "Clips/Goal close-ups/Goal close-up 01.mp4"
```

## Review two or more angles together

Give one input per angle, each a single file or folder of contiguous chapters.

```bash
python "$scanner" "/path/to/net" "/path/to/sideline.mov" \
  --sync-audio -o ~/Videos/two-angles-review
```

This aligns sound transients to the first input. It requires at least 30 seconds of shared sound and overlap covering at least one third of the shorter recording. The estimate has 0.1 second resolution and assumes continuous recording with a constant offset. Check a common kick or whistle and verify the alignment again near the end. Clock drift, pauses and different microphones can interfere. The test on this machine recovered a 12.4 second delay between two edits of the same recording. Separate physical cameras have yet to be tested.

If the second camera began 12.4 seconds later, replace `--sync-audio` with `--offsets 0,12.4`. Use `--offsets 0,-12.4` if it began earlier. The script groups nearby hits and displays every available angle. It uses the first angle with a football preview for the highlights reel. Without either option, recordings remain independent.

## Review and export

1. Open `index.html` locally. Use ← and → between plays. **Play from −2s** starts just before the suggested time. You can slow playback to 0.5× or 0.25×.
2. Pause on the crossing and choose **Set time here** to refine a timestamp. Mark the play **Goal**, **Possible** or **Dismissed**. Only **Goal** goes in the reel.
3. Click **Export decisions** before closing the tab. Save the CSV and rerun the same scan with the two extra options below. Browser edits stay in memory until exported.

```bash
python "$scanner" \
  --labels ~/Downloads/decisions.csv --reel
```

To add a missed goal, append a CSV row using the timeline number, elapsed seconds, status and note. Leave the optional `detected` field empty for new rows. Preserve input order, sync settings and timeline numbers when applying a decisions file.

| File | Contents |
| --- | --- |
| `Clips/` | Individual goals in the working directory, separate from the review. |
| `index.html`, `previews/` | Offline player and previews. Keep them together. Open original requires the source drive and a supported browser codec. |
| `goals.csv` | Reviewed goals with both elapsed and file-local times, one row per available view. |
| `goals.mp4` | Generated when `--reel` is used and there are goals to include. |
| `review.csv` | Every decision, original file and clip, one row per available view. |
| `candidates.csv` | Original ranked detections before review, with trigger times and cues. |
| `sources.csv` | Individual sources, proxy choices, timeline and angle numbers, start offsets, lengths, playback `fps` and the `slow_motion` flag. |
| `.goal-cache/` | Reusable motion and audio features. Safe to remove after a scan. |

The review resolution settings do not reduce the resolution of standalone stream copies. `--clips auto` makes 480p review clips and uses originals for 720p Goal and Possible clips on the reviewed run. Use `--clips hd` for all 720p previews, `--originals` to disable proxy analysis, or `--clips none` for links and timestamps only. Reuse the same output folder for the same match to use cached features and previews. Previously generated files may remain when a later run omits a reel or changes the list of plays. The current review page links only the current outputs. The HTML and CSV files contain absolute paths, so check them before sharing.

Use `python "$scanner" --help` for all options.

## Automatic camera alignment

Run `.venv/bin/python match_angles.py "/path/to/game"` to align the cameras on a shared match clock. Each folder gets its own clock. Use `--by-recording` for independent timelines. The scanner respects saved reviews and keeps new suggestions as candidates. Use `--markers-only` to examine the CSV files before exporting any clips.

Use `--reference` to change the clock camera. The first view of each highlight still favours Veo or another halfway camera. The following example uses two kick-offs, two verified goals and a silent drone. All event times are on the chosen reference recording. Omit the kick-offs to estimate them. Supply as many or as few period starts as the game needs.

```bash
.venv/bin/python match_angles.py "/path/to/game" --reference "Veo.mp4" \
  --kickoff 12:30 --kickoff 1:02:16 \
  --goal 15:55 --goal 1:24:49 \
  --anchor "DJI_0032.MP4@01:15=09:30" --markers-only --save

.venv/bin/python match_angles.py "/path/to/game"
```

The folder defaults to the working directory. Times accept seconds or clock notation. Repeat `--possible` to add unconfirmed events. Providing any goal or possible time replaces the proposed event list for this run. Otherwise the worker uses the saved match, a compatible review, or automatic suggestions in that order. It maps reviewed events from each source timeline to the reference, including across sequential GoPro chapters. Times within six seconds of the first detection in a group share one marker, with confirmed times taking priority.

Use `--save` to remember choices under the local state directory. `--markers-only` leaves out video exports. Existing files trigger a prompt in a terminal. For unattended use the default is to skip conflicts. `--skip-existing` or `--replace` makes the choice explicit for both reports and clips. Replacing individual targets leaves older folders with different names intact.

To match a slow-motion camera to a normal-speed reference, supply two shared moments in increasing order. Each pair gives camera time first and reference time second. For example, `--anchor "Slow_Mo.mp4@01:00=00:30,05:00=02:30"` maps a camera running at half speed. A single pair sets only an offset. Use two pairs with `match_angles.py` when clocks run at different speeds. The `goal_finder.py --offsets` option assumes equal speeds.

The automatic matcher compares short sound spectra at several places in each recording. It estimates slow clock drift and splits the mapping at large jumps. Coverage edges are approximate. Wind, distant microphones, repeated sounds, music and edits can cause gaps or incorrect matches. Verify close calls against the video. Only shared-clock mode requires the chosen recording to cover the events you enter. A camera that cannot hear the pitch can use a manual shared moment. The automatic scanner never promotes a candidate into a confirmed goal.

## Multi-camera highlights

From the checkout, use the same worker as the [Football Clips menu](README.md#create-a-highlights-video). Finished highlights and their score files go in each match folder alongside `Clips`. The individual angle clips and CSV reports stay inside `Clips`.

```bash
.venv/bin/python match_angles.py "/path/to/game" --highlights
.venv/bin/python match_angles.py "/path/to/season" --highlights --recursive --style all --skip-existing
.venv/bin/python match_angles.py "/path/to/game" --highlights --goal 15:55 --possible 33:40 --goal 1:24:49 --save
```

The first command reuses grouped clips. The second processes each match separately, including matches with grouped clips and no original recordings. The third exports the angle clips and makes two videos. `Highlights - Extended.mp4` includes the play at 33:40. `Highlights - Goals only.mp4` includes the two goals and their replays. Both check for visible play. All-goal inputs produce one `Highlights.mp4`. With only possible events, the app creates just the extended edit.

Use `--style best` for up to two selected replays, `--style all` for every short replay or `--style full` for all clips at their full length. A fresh match can use individually labelled, numbered goal clips from its own `Highlights` folder if their audio matches uniquely. Check the suggested times in Nemo or supply explicit times. The **Event** column in new reports records Goal or Play for each angle.

To add a score on the command line, supply one letter per retained goal in playing order. For example, Home scores first and Away equalises in this two-goal match.

```bash
.venv/bin/python match_angles.py "/path/to/game" --highlights --scorers HA --shirts 221B4B D58722
```

The two shirt colours are six-digit RGB values in home and away order. The default colours are blue and red. Add `--start-score 2 1` to begin at 2–1. Without `--scorers`, the command-line export omits the score. Add `--no-score-time` to omit all on-screen graphics and append ` - No score or time` to each video name. Use the [Nemo scoreline window](README.md#add-a-running-score) for automatic estimates of shirt colours and attack direction for each match in a season.

Recursive runs share conflict choices and keep each game's timestamps independent. Individual camera, timing and score overrides apply to a single match. `--markers-only` cannot be combined with `--highlights`. The separate `goal_finder.py --reel` command still produces a single-view review reel.

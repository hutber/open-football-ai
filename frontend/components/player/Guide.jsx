import { Dialog } from "../Shell";
export default function Guide({ close }) {
  return (
    <Dialog id="guide" onClose={close}>
      <h2>Build a player reel</h2>
      <ol>
        <li>
          Choose <strong>New player</strong> and enter a name. Click the video to pause on a clear
          back view. Turn on <strong>Select player</strong> above <strong>Track here</strong> and
          click the shirt in the match camera.
        </li>
        <li>
          Choose <strong>Add view</strong> to save the selection. Save clear back, front and
          side views of the same player. Use <strong>Scan full match</strong> to search across the
          recording. An amber box with a question mark shows a possible match. Choose{" "}
          <strong>Nearest sighting</strong> to check a passage near the playhead. Only touches you
          include go into the reel.
        </li>
        <li>
          Choose <strong>Track here</strong> to follow one passage, up to 24 seconds each way.{" "}
          <strong>Use as reference</strong> also updates the search for similar numbers across the
          match.
        </li>
        <li>
          Click a shirt thumbnail to check another sighting, or scan the suggestions for possible
          touches within 12 seconds either side. Use the red × to remove a wrong shirt, even while a
          scan is running. The next full match scan in this game also leaves out near copies of
          the sightings you removed. Choose <strong>Removed</strong> to restore it. Existing touch reviews stay
          unchanged. This pilot looks for white numbers on purple or red shirts. When two players
          are close, it can also compare visible skin above the collar if several frames are clear.
          Check the player again after a crowd or a camera cut.
        </li>
        <li>
          Overlapping touches share one clip. Click the picture to play the whole passage or a time
          beneath it to edit just that touch. The tick adds it to the reel or takes it out while
          keeping the card. The red × deletes the touch and its cut. <strong>Undo</strong> above the
          cards brings it back. Use <strong>Mark touch</strong> to add a moment at the playhead.
        </li>
        <li>
          Play a review card and choose <strong>Repeat</strong> to loop the clip. Click Repeat again
          to stop at the end. <strong>−5</strong> starts it five seconds earlier and{" "}
          <strong>+5</strong> ends it five seconds later. Hold the timeline or choose{" "}
          <strong>Edit cut</strong>. Drag either edge to trim or drag the middle to move the cut.
          The gold marker shows the original touch. Edits save automatically. Use Reset to restore
          the default cut. Choose Done and click the match timeline to return to normal seeking.
        </li>
        <li>
          Choose <strong>Download clip</strong> under the video or on the selected touch to save the
          visible cameras in one MP4 with match audio. Three or four cameras download in a
          2×2 grid. Click a view in the preview to adjust its
          time range, zoom and player box. Zoom in and drag the picture to fix the framing for that
          camera. Choose <strong>Reset framing</strong> to restore automatic centring. For a box on
          an alternate camera, tick{" "}
          <strong>Show player box and name</strong> and click the player's shirt in that view.
        </li>
        <li>
          Choose a <strong>Colour</strong> preset or use <strong>Load LUT</strong> for a 3D .cube
          file. Open <strong>Adjust</strong> to fine-tune that camera. Compare with{" "}
          <strong>Show original</strong>, then choose <strong>Show edits</strong> to download.
        </li>
        <li>
          Click a camera name on a touch card or below the player to switch that view on or off.
          Up to four play together: two or three side by side, four in a square. The{" "}
          <strong>angles</strong> badge switches on a touch's close views beside the match camera.
          Buttons with a dashed edge are cameras that were recording but not picked as a close
          view. Choose <strong>In reel…</strong> and untick a view to leave it out of the export. Use{" "}
          <strong>Find other angles</strong> for touches you marked yourself.
        </li>
        <li>
          The reel uses your saved cuts, defaulting to four seconds before and three after each
          touch. It extends cuts to keyframes and joins overlapping sections in{" "}
          <strong>Clips / Player highlights</strong>. Your edits stay on this computer.
        </li>
      </ol>
      <p>
        Double-click or double-tap the left half of the video to rewind 5 seconds or the right half
        to skip ahead. Each extra quick tap adds 5 seconds. Your saved cuts stay unchanged.
      </p>
      <p>
        Turn off <strong>Select player</strong> to play or pause by clicking the video. Space works
        in either mode. Use ← and → to step one frame or click the clock to jump to a time.
      </p>
      <button className="lime" id="dismiss" onClick={close}>
        Got it
      </button>
    </Dialog>
  );
}

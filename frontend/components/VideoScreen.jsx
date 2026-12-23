import { useEffect, useRef, useState } from "react";

const DOUBLE_CLICK_MS = 320;
const CONTINUE_MS = 650;

export default function VideoScreen({ video, onSingle, onSkip, style, children }) {
  const taps = useRef(null);
  const [seconds, setSeconds] = useState(0);

  useEffect(() => {
    function cancel() {
      clearTimeout(taps.current?.timer);
      taps.current = null;
      setSeconds(0);
    }
    function outside(e) {
      if (taps.current && !video.current?.parentElement.contains(e.target)) cancel();
    }
    document.addEventListener("pointerdown", outside, true);
    document.addEventListener("keydown", cancel, true);
    return () => {
      clearTimeout(taps.current?.timer);
      document.removeEventListener("pointerdown", outside, true);
      document.removeEventListener("keydown", cancel, true);
    };
  }, [video]);

  function click(e) {
    if (!e.target.matches("video, canvas") || video.current.readyState < 1) return;
    const rect = e.target.getBoundingClientRect();
    const x = (e.clientX - rect.left) / rect.width;
    const direction = x < 0.5 ? -1 : 1;
    const previous = taps.current;
    clearTimeout(previous?.timer);
    if (previous?.direction !== direction) {
      // Keep the frame and shirt position from the click while waiting for a second tap.
      const point = { x, y: (e.clientY - rect.top) / rect.height, t: video.current.currentTime };
      setSeconds(0);
      taps.current = {
        direction,
        total: 0,
        timer: setTimeout(() => {
          taps.current = null;
          onSingle(point);
        }, DOUBLE_CLICK_MS),
      };
      return;
    }
    const step = direction * 5;
    const total = previous.total + step;
    onSkip(step);
    setSeconds(total);
    taps.current = {
      direction,
      total,
      timer: setTimeout(() => {
        taps.current = null;
        setSeconds(0);
      }, CONTINUE_MS),
    };
  }

  return (
    <div id="screen" style={style} onClick={click}>
      {children}
      {seconds !== 0 && (
        <span
          key={seconds}
          className={"skipFeedback " + (seconds > 0 ? "forward" : "backward")}
          role="status"
        >
          <svg viewBox="0 0 24 24" aria-hidden="true">
            <path d="m5 5 7 7-7 7m8-14 7 7-7 7" />
          </svg>
          {seconds > 0 ? "+" : "−"}
          {Math.abs(seconds)} s
        </span>
      )}
    </div>
  );
}

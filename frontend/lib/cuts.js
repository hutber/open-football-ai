import { useEffect, useRef } from "react";
import { stamp } from "./football";
export const clamp = (n, a, b) => Math.max(a, Math.min(n, b));
export const precise = (t) => stamp(t) + "." + String(Math.floor((t % 1) * 100)).padStart(2, "0");
export const lengthText = ([a, b]) => Number((b - a).toFixed(2)) + " s";
export { cutOf } from "./reviewClips.mjs";
// How far either side of a touch its cut may reach. Keep in step with CUT_REACH in veo_reel.py.
export const CUT_REACH = 120;
export const limits = (e, duration, r = CUT_REACH) => [
  Math.max(0, e.t - r),
  Math.min(duration, e.t + r),
];
export function useHold(click, hold) {
  const timer = useRef(null);
  const held = useRef(false);
  const cancel = () => clearTimeout(timer.current);
  useEffect(() => cancel, []);
  return {
    onPointerDown(e) {
      if (!e.isPrimary || e.button !== 0) return;
      cancel();
      held.current = false;
      if (hold)
        timer.current = setTimeout(() => {
          held.current = true;
          hold();
        }, 500);
    },
    onPointerUp: cancel,
    onPointerLeave: cancel,
    onPointerCancel: cancel,
    onContextMenu(e) {
      if (held.current) e.preventDefault();
    },
    onClick(e) {
      if (!held.current || !e.detail) click();
      held.current = false;
    },
  };
}

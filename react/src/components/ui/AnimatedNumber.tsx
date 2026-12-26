// Based on Tally count-up.tsx: show the real initial value and animate later changes only.
import { useEffect, useRef, useState } from "react";
import useAnimationActive from "./useAnimationActive";
export default function AnimatedNumber({ value, format }: { value: number; format: (value: number) => string }) {
  const [shown, setShown] = useState(value);
  const previous = useRef(value);
  const root = useRef<HTMLSpanElement>(null);
  const active = useAnimationActive(root);
  useEffect(() => {
    const query = window.matchMedia("(prefers-reduced-motion: reduce)");
    const from = previous.current;
    if (from === value) return;
    let frame = 0;
    const finish = () => { cancelAnimationFrame(frame); previous.current = value; setShown(value); };
    if (!active || query.matches || !Number.isFinite(from) || !Number.isFinite(value)) { finish(); return; }
    const onChange = () => { if (query.matches) finish(); };
    query.addEventListener("change", onChange);
    const start = performance.now();
    const tick = (now: number) => {
      const t = Math.min(1, (now - start) / 600);
      const current = from + (value - from) * (1 - (1 - t) ** 3);
      previous.current = current;
      setShown(current);
      if (t < 1) frame = requestAnimationFrame(tick);
    };
    frame = requestAnimationFrame(tick);
    return () => { cancelAnimationFrame(frame); query.removeEventListener("change", onChange); };
  }, [value, active]);
  return <span ref={root} aria-label={format(value)}>{format(shown)}</span>;
}

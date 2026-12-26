// Adapted from MotionUIKit Tally revenue-gauge-dial.tsx (licensed local resource).
import type { CSSProperties } from "react";
import "./ui-review.css";

export const DIAL_TICKS = 72

// Rounded, so the server and the browser write the same coordinates
const round = (value: number) => Math.round(value * 100) / 100

// One tick of a half circle, from the left end over the top to the right end
const tick = (index: number, count: number, inner: number, outer: number) => {
  const angle = Math.PI + (index / (count - 1)) * Math.PI
  const cos = Math.cos(angle)
  const sin = Math.sin(angle)

  return {
    x1: round(320 + inner * cos),
    y1: round(320 + inner * sin),
    x2: round(320 + outer * cos),
    y2: round(320 + outer * sin)
  }
}

const OUTER = Array.from({ length: DIAL_TICKS }, (_, index) => tick(index, DIAL_TICKS, 262, 304))
const INNER = Array.from({ length: 120 }, (_, index) => tick(index, 120, 236, 248))

type Props = { label: string; actual: unknown; expected: unknown };

function count(value: unknown): number | null {
  if (typeof value !== "number" && typeof value !== "string") return null;
  if (typeof value === "string" && !value.trim()) return null;
  const n = Number(value);
  return Number.isSafeInteger(n) && n >= 0 ? n : null;
}

export default function CoverageGauge({ label, actual, expected }: Props) {
  const a = count(actual);
  const e = count(expected);
  const ratio = a !== null && e !== null && e > 0 ? a / e : null;
  const lit = ratio === null ? 0 : Math.round(DIAL_TICKS * Math.min(1, ratio));
  const tone = ratio === null ? "neutral" : ratio === 1 ? "ok" : "review";
  return (
    <div className={`smhui-gauge smhui-gauge--${tone}`}>
      <span className="smhui-gauge-label">{label}</span>
      <svg viewBox="0 0 640 330" fill="none" stroke="currentColor" aria-hidden="true">
        {INNER.map((line, i) => <line key={i} {...line} strokeWidth={1} opacity={0.28} />)}
        {OUTER.map((line, i) => <line key={i} {...line} strokeWidth={4} strokeLinecap="round"
          className={i < lit ? "smhui-gauge-tick is-lit" : "smhui-gauge-tick"}
          style={{ "--smhui-delay": `${i * 5}ms` } as CSSProperties} />)}
      </svg>
      <strong>{ratio === null ? "N/A" : `${(ratio * 100).toFixed(1)}%`}</strong>
      <small>{a === null ? "Unknown" : a} / {e === null ? "unknown" : e} scheduled</small>
    </div>
  );
}

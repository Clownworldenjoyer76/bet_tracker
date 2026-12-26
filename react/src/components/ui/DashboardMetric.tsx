// Reuse the Tally-derived animated number from batch 1. Preserve each page's formatting.
import AnimatedNumber from "./AnimatedNumber";
import "./ui-sports.css";

function finite(value: unknown): number | null {
  if (typeof value !== "number" && typeof value !== "string") return null;
  if (typeof value === "string" && !value.trim()) return null;
  const n = Number(value);
  return Number.isFinite(n) ? n : null;
}
export default function DashboardMetric({ value, display, format, rate = false }: {
  value: unknown; display: string; format: (n: number) => string; rate?: boolean;
}) {
  const n = finite(value);
  // Only animate when the exact final formatting is preserved. No missing-value coercion.
  const canAnimate = n !== null && display !== "" && format(n) === display;
  const ratio = rate && n !== null && n >= 0 && n <= 1 ? n : null;
  return <>
    {canAnimate && n !== null ? <AnimatedNumber value={n} format={format} /> : display}
    {ratio !== null && <span className="smhui3-rate">
      <meter min={0} max={1} value={ratio} aria-label="Reported win rate" />
      <span>{(ratio * 100).toFixed(1)}%</span>
    </span>}
  </>;
}

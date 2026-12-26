// Axiom-inspired interactive mathematical board. Its niceStep axis helper is reused below.
import { useState } from "react";
import "./ui-review.css";

// The next round number (1, 2 or 5 times a power of ten) at or above `raw`, for axis ticks
export const niceStep = (raw: number) => {
  const power = 10 ** Math.floor(Math.log10(Math.max(raw, 1e-6)))

  return [1, 2, 5, 10].map(factor => factor * power).find(step => step >= raw) ?? 10 * power
}

export type CalibrationPoint = { label: string; predicted: number; actual: number; count: number };
const x = (v: number) => 48 + v * 300;
const y = (v: number) => 230 - v * 200;
const pct = (v: number) => `${(v * 100).toFixed(1)}%`;
const step = niceStep(1 / 5);
const ticks = Array.from({ length: Math.round(1 / step) + 1 }, (_, i) => i * step);

export default function CalibrationPlot({ points }: { points: CalibrationPoint[] }) {
  const [selected, setSelected] = useState<string | null>(null);
  const active = points.find(point => point.label === selected) ?? points[0];
  if (!active) return <p className="smhui-note">No graded records with valid model probabilities.</p>;
  return (
    <section className="smhui-calibration" aria-label="Calibration plot">
      <svg viewBox="0 0 380 270" role="img" aria-label="Predicted probability versus actual win rate. Dashed diagonal indicates perfect calibration. Values are available below the plot.">
        {ticks.map((v, i) => <g key={i}>
          <line x1={x(0)} x2={x(1)} y1={y(v)} y2={y(v)} className="smhui-cal-grid" />
          <line x1={x(v)} x2={x(v)} y1={y(0)} y2={y(1)} className="smhui-cal-grid" />
          <text x={x(v)} y={249} textAnchor="middle">{Math.round(v * 100)}%</text>
          <text x={38} y={y(v)+4} textAnchor="end">{Math.round(v * 100)}%</text>
        </g>)}
        <line x1={x(0)} x2={x(1)} y1={y(0)} y2={y(1)} className="smhui-cal-perfect" />
        <text x={198} y={265} textAnchor="middle">Predicted probability</text>
        <text x={48} y={17}>Actual win rate</text>
        {points.map(point => <circle key={point.label} cx={x(point.predicted)} cy={y(point.actual)}
          r={point.label === active.label ? 6 : 4} className="smhui-cal-point" />)}
      </svg>
      <p className="smhui-note">Dashed line = perfect calibration. Each dot represents a probability bucket.</p>
      <div className="smhui-cal-buttons" aria-label="Select probability bucket">
        {points.map(point => <button type="button" key={point.label} aria-pressed={point.label === active.label}
          onClick={() => setSelected(point.label)}>{point.label}</button>)}
      </div>
      <p className="smhui-cal-result" aria-live="polite"><strong>{active.label}</strong> | Predicted {pct(active.predicted)} | Actual {pct(active.actual)} | {active.count} graded records</p>
    </section>
  );
}

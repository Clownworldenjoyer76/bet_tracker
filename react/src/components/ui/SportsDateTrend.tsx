// Tally day-bars-inspired historical win-rate chart. Reported values only, no extrapolation.
import { useId, useState } from "react";
import "./ui-sports.css";

type Point = { date: string; rate: number; count: number | null };
function readNumber(value: unknown): number | null {
  if (typeof value !== "number" && typeof value !== "string") return null;
  if (typeof value === "string" && !value.trim()) return null;
  const n = Number(value);
  return Number.isFinite(n) ? n : null;
}
function readDate(value: unknown): string | null {
  if (typeof value !== "string" || !/^\d{4}[-_]\d{2}[-_]\d{2}$/.test(value)) return null;
  const iso = value.replaceAll("_", "-");
  const date = new Date(iso + "T00:00:00Z");
  return Number.isFinite(date.getTime()) && date.toISOString().slice(0, 10) === iso ? iso : null;
}
export function sportsDatePoints(rows: unknown, dateKey: string, rateKey: string, countKey: string): Point[] {
  if (!Array.isArray(rows)) return [];
  const points = new Map<string, Point>();
  const duplicates = new Set<string>();
  for (const raw of rows) {
    if (!raw || typeof raw !== "object" || Array.isArray(raw)) continue;
    const row = raw as Record<string, unknown>;
    const date = readDate(row[dateKey]);
    if (!date) continue;
    const rate = readNumber(row[rateKey]);
    const count = readNumber(row[countKey]);
    if (rate === null || rate < 0 || rate > 1 || count === 0) continue;
    if (points.has(date)) duplicates.add(date);
    points.set(date, { date, rate, count: count !== null && count > 0 && Number.isSafeInteger(count) ? count : null });
  }
  // Multiple rows for a date might represent different markets. Do not aggregate rates blindly.
  if (duplicates.size) return [];
  return Array.from(points.values()).sort((a,b) => a.date.localeCompare(b.date));
}
export default function SportsDateTrend({ rows, dateKey, rateKey, countKey }: {
  rows: unknown; dateKey: string; rateKey: string; countKey: string;
}) {
  const id = useId();
  const [selected, setSelected] = useState("");
  const all = sportsDatePoints(rows, dateKey, rateKey, countKey);
  const points = all.slice(-30);
  if (points.length < 2) return null;
  const active = points.find(p => p.date === selected) ?? points[points.length - 1];
  const pct = (n: number) => (n * 100).toFixed(1) + "%";
  return <section className="smhui3-trend" aria-labelledby={id + "-title"}>
    <h3 id={id + "-title"}>Historical win rate by date</h3>
    <p className="smhui3-muted">Latest {points.length} reported dates, equally spaced. Dates without a valid reported rate are omitted.</p>
    <svg className="smhui3-chart" viewBox="0 0 600 160" aria-hidden="true">
      {[0, .25, .5, .75, 1].map(v => <g key={v}>
        <line x1={42} x2={590} y1={139 - 126*v} y2={139 - 126*v} stroke="currentColor" opacity={.18}/>
        <text x={35} y={143 - 126*v} textAnchor="end" fontSize={10} fill="currentColor">{Math.round(v*100)}%</text>
      </g>)}
      {points.map((p,i) => {
        const step = 548 / points.length;
        const h = 126*p.rate;
        return <rect key={p.date} x={42+i*step+step*.16} y={139-h} width={step*.68} height={h}
          fill="currentColor" opacity={p.date === active.date ? 1 : .42} rx={1}/>;
      })}
      <text x={42} y={155} fontSize={10} fill="currentColor">{points[0].date}</text>
      <text x={590} y={155} textAnchor="end" fontSize={10} fill="currentColor">{points[points.length-1].date}</text>
    </svg>
    <div className="smhui3-trend-controls">
      <label htmlFor={id + "-date"}>Inspect date</label>
      <select id={id + "-date"} value={active.date} onChange={e => setSelected(e.target.value)}>
        {points.map(p => <option key={p.date} value={p.date}>{p.date}</option>)}
      </select>
      <output>{pct(active.rate)} reported win rate · {active.count === null ? "count unavailable" : `${active.count.toLocaleString()} reported records`}</output>
    </div>
    <details className="smhui3-details"><summary>Chart data and limitations</summary>
      <p>Rates are as reported by the existing dashboard, not recomputed. Small samples can be volatile. This is historical information, not a prediction.</p>
      <div className="smhui3-table"><table><thead><tr><th scope="col">Date</th><th scope="col">Reported win rate</th><th scope="col">Reported records</th></tr></thead><tbody>
        {points.map(p => <tr key={p.date}><th scope="row">{p.date}</th><td>{pct(p.rate)}</td><td>{p.count === null ? "N/A" : p.count.toLocaleString()}</td></tr>)}
      </tbody></table></div>
    </details>
  </section>;
}

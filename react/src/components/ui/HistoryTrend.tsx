// Tally-inspired historical chart: real observed records, no demo or forecast data.
import { useId, useMemo, useState } from "react";
import "./ui-history.css";

export type HistoryPointRow = { game_date: string; result: string; profit_unit: number | null };
export type HistoryRange = { from: string; to: string };
export const allHistory: HistoryRange = { from: "", to: "" };
export function historyDate(value: string): string | null {
  const match = /^(\d{4})[-_](\d{2})[-_](\d{2})$/.exec(value.trim());
  if (!match) return null;
  const key = `${match[1]}-${match[2]}-${match[3]}`;
  const parsed = new Date(`${key}T00:00:00Z`);
  return Number.isFinite(parsed.getTime()) && parsed.toISOString().slice(0, 10) === key ? key : null;
}
export function filterHistoryRange<T extends HistoryPointRow>(rows: T[], range: HistoryRange): T[] {
  if (!range.from && !range.to) return rows;
  if (range.from && range.to && range.from > range.to) return [];
  return rows.filter(row => {
    const date = historyDate(row.game_date);
    return date !== null && (!range.from || date >= range.from) && (!range.to || date <= range.to);
  });
}
export function HistoryDateFilter({ range, onChange }: { range: HistoryRange; onChange: (range: HistoryRange) => void }) {
  const invalid = Boolean(range.from && range.to && range.from > range.to);
  return <section className="smhui2-filter" aria-label="History date filter">
    <label>From <input type="date" value={range.from} onChange={event => onChange({ ...range, from: event.target.value })} /></label>
    <label>Through <input type="date" value={range.to} onChange={event => onChange({ ...range, to: event.target.value })} /></label>
    <button type="button" onClick={() => onChange(allHistory)} disabled={!range.from && !range.to}>All dates</button>
    {invalid && <span role="alert">Start date must not follow the end date.</span>}
  </section>;
}

type Day = { date: string; count: number; wins: number; losses: number; known: number; profit: number };
export function historyDays(rows: HistoryPointRow[]): Day[] {
  const byDate = new Map<string, Day>();
  for (const row of rows) {
    if (!["win", "loss", "push"].includes(row.result)) continue;
    const date = historyDate(row.game_date);
    if (!date) continue;
    let day = byDate.get(date);
    if (!day) { day = { date, count: 0, wins: 0, losses: 0, known: 0, profit: 0 }; byDate.set(date, day); }
    day.count++;
    if (row.result === "win") day.wins++;
    if (row.result === "loss") day.losses++;
    if (typeof row.profit_unit === "number" && Number.isFinite(row.profit_unit)) { day.known++; day.profit += row.profit_unit; }
  }
  return Array.from(byDate.values()).sort((a, b) => a.date.localeCompare(b.date));
}
const units = (n: number) => `${n > 0 ? "+" : ""}${n.toFixed(2)} u`;
const count = (n: number) => n.toLocaleString();
export default function HistoryTrend({ rows, maxDates = 30 }: { rows: HistoryPointRow[]; maxDates?: number }) {
  const id = useId();
  const [metric, setMetric] = useState<"profit" | "count">("profit");
  const [selection, setSelection] = useState<string | null>(null);
  const all = useMemo(() => historyDays(rows), [rows]);
  const days = all.slice(-maxDates);
  const chosen = days.findIndex(day => day.date === selection);
  const index = chosen >= 0 ? chosen : days.length - 1;
  if (!days.length) return <section className="smhui2-card"><h2>Historical performance</h2><p>No dated completed records to chart.</p></section>;
  const values: (number | null)[] = days.map(day => metric === "count" ? day.count : day.known ? day.profit : null);
  const numeric = values.filter((v): v is number => v !== null);
  const low = Math.min(0, ...numeric), high = Math.max(0, ...numeric);
  const spread = high - low || 1;
  const width = 640, height = 220, left = 66, right = 16, top = 12, bottom = 36;
  const plotWidth = width - left - right, plotHeight = height - top - bottom;
  const x = (i: number) => left + (i + 0.5) * plotWidth / days.length;
  const y = (v: number) => top + (high - v) / spread * plotHeight;
  const zero = y(0);
  const bar = Math.min(36, plotWidth / days.length * 0.65);
  const day = days[index];
  const known = days.reduce((sum, d) => sum + d.known, 0);
  const total = days.reduce((sum, d) => sum + d.count, 0);
  const labels = Array.from(new Set([0, Math.floor((days.length - 1) / 2), days.length - 1]));
  const axis = Array.from(new Set([high, (high + low) / 2, low, 0])).sort((a,b) => b-a);
  const format = metric === "profit" ? units : count;
  return <section className="smhui2-card smhui2-chart" aria-labelledby={`${id}-title`}>
    <div className="smhui2-heading"><h2 id={`${id}-title`}>Historical performance</h2><div className="smhui2-toggle" aria-label="Chart metric">
      <button type="button" aria-pressed={metric === "profit"} onClick={() => setMetric("profit")}>Daily P/L</button>
      <button type="button" aria-pressed={metric === "count"} onClick={() => setMetric("count")}>Completed records</button>
    </div></div>
    <p className="smhui2-note">{days.length} most recent completed dates in scope; equal spacing represents observed dates, not elapsed time. {all.length > days.length ? `${all.length - days.length} earlier dates not plotted.` : ""}</p>
    {metric === "profit" && <p className="smhui2-note">Recorded profit units available for {known.toLocaleString()} of {total.toLocaleString()} plotted records. Missing profit is not treated as zero. Partial days show only recorded profit.</p>}
    {numeric.length ? <svg viewBox={`0 0 ${width} ${height}`} className="smhui2-plot" role="img" aria-label={metric === "profit" ? "Daily recorded profit or loss in units" : "Completed records per observed date"} onPointerMove={event => {
      if (event.pointerType !== "mouse") return;
      const bounds = event.currentTarget.getBoundingClientRect();
      if (!bounds.width) return;
      const pos = (event.clientX - bounds.left) * width / bounds.width;
      const next = Math.max(0, Math.min(days.length - 1, Math.floor((pos - left) / plotWidth * days.length)));
      setSelection(days[next].date);
    }}>
      {axis.map(v => <g key={v}><line x1={left} x2={width-right} y1={y(v)} y2={y(v)} className={v === 0 ? "smhui2-zero" : "smhui2-grid"}/><text x={left-8} y={y(v)+4} textAnchor="end">{metric === "profit" ? Number(v.toFixed(2)) : Number(v.toFixed(1))}</text></g>)}
      {values.map((v, i) => v === null ? <text key={days[i].date} x={x(i)} y={zero-5} textAnchor="middle">·</text> : <rect key={days[i].date} x={x(i)-bar/2} y={v >= 0 ? y(v) : zero} width={bar} height={Math.max(1, Math.abs(y(v)-zero))} rx={1} className={`${v < 0 ? "smhui2-negative" : "smhui2-positive"}${index === i ? " smhui2-selected" : ""}`}><title>{days[i].date}: {format(v)}</title></rect>)}
      {labels.map(i => <text key={i} x={x(i)} y={height-9} textAnchor="middle">{days[i].date.slice(5)}</text>)}
    </svg> : <p>No recorded profit values are available for these dates.</p>}
    <label className="smhui2-range">Inspect date <input type="range" min={0} max={days.length-1} value={index} disabled={days.length === 1} aria-valuetext={day.date} onChange={event => setSelection(days[Number(event.target.value)].date)} /></label>
    <p className="smhui2-detail"><strong>{day.date}</strong> · {count(day.count)} completed · {day.wins + day.losses ? `${(100 * day.wins / (day.wins + day.losses)).toFixed(1)}% win rate` : "Win rate N/A"} · {day.known ? units(day.profit) : "Profit N/A"} ({day.known}/{day.count} profit values)</p>
    <details className="smhui2-data"><summary>Chart data table</summary><div className="smhui2-scroll"><table><thead><tr><th>Date</th><th>Completed</th><th>Win rate</th><th>Recorded P/L</th><th>Profit records</th></tr></thead><tbody>{days.map(d => <tr key={d.date}><td>{d.date}</td><td>{count(d.count)}</td><td>{d.wins+d.losses ? `${(100*d.wins/(d.wins+d.losses)).toFixed(1)}%` : "N/A"}</td><td>{d.known ? units(d.profit) : "N/A"}</td><td>{d.known}/{d.count}</td></tr>)}</tbody></table></div></details>
  </section>;
}

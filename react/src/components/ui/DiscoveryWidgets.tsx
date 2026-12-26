// CSS/React adaptations of MotionUIKit Team Dock, Forma Class Deck, Tally Bar Strip,
// Exploded Stack and Kiln Nav Window. No demo records, extra libraries or polling.
import { useRef, useState } from "react";
import "./ui-discovery.css";

type DockItem = { id: string; name: string; logo: string; abbr: string };
export function TeamLogoDock({ items, onSelect, selected, label }: {
  items: DockItem[]; onSelect: (id: string) => void; selected?: string; label: string;
}) {
  const strip = useRef<HTMLDivElement>(null);
  if (!items.length) return null;
  const move = (direction: number) => {
    const el = strip.current;
    if (el) el.scrollBy({ left: direction * Math.max(100, el.clientWidth * .8), behavior: "auto" });
  };
  return <section className="smhui5-panel smhui5-dock" aria-label={label}>
    <div className="smhui5-head"><h2>{label}</h2><div className="smhui5-controls">
      <button type="button" onClick={() => move(-1)} aria-label="Scroll teams left">‹</button>
      <button type="button" onClick={() => move(1)} aria-label="Scroll teams right">›</button>
    </div></div>
    <div className="smhui5-dock-strip" ref={strip}>
      {items.map((item, index) => <button type="button" key={item.id + ":" + index} className="smhui5-dock-item"
        title={item.name} aria-label={item.name} aria-pressed={selected === undefined ? undefined : selected === item.id}
        onClick={() => onSelect(item.id)}>
        <span className="smhui5-logo">{item.logo ? <img key={item.logo} loading="lazy" src={item.logo} alt="" onError={event => { event.currentTarget.hidden = true; }} /> : null}<span>{item.abbr || item.name.slice(0, 3)}</span></span>
        <span className="smhui5-team-name">{item.name}</span>
      </button>)}
    </div>
    <p className="smhui5-note">Scroll or use the arrow buttons to browse teams.</p>
  </section>;
}

type NewsItem = { league: string; label: string; headline: string; img: string; url: string; source: string; date: Date | null };
function httpLink(value: string): string | null {
  try { const url = new URL(value); return url.protocol === "https:" || url.protocol === "http:" ? url.href : null; }
  catch { return null; }
}
export function FeaturedNews({ articles }: { articles: NewsItem[] }) {
  const strip = useRef<HTMLDivElement>(null);
  const items = articles.slice(0, 6);
  if (!items.length) return null;
  const move = (direction: number) => {
    const el = strip.current;
    if (el) el.scrollBy({ left: direction * Math.max(100, el.clientWidth * .8), behavior: "auto" });
  };
  return <section className="smhui5-panel" aria-label="Latest matching headlines">
    <div className="smhui5-head"><h2>Latest matching headlines</h2><div className="smhui5-controls">
      <button type="button" onClick={() => move(-1)} aria-label="Previous headlines">‹</button>
      <button type="button" onClick={() => move(1)} aria-label="Next headlines">›</button>
    </div></div>
    <div className="smhui5-news-strip" ref={strip}>
      {items.map((article, index) => { const href = httpLink(article.url); const image = httpLink(article.img); return <article className="smhui5-news-card" key={article.league + ":" + index}>
        {image ? <img key={image} loading="lazy" src={image} alt="" onError={event => { event.currentTarget.hidden = true; }} /> : null}
        <small>{article.label || article.league}</small>
        <h3>{href ? <a href={href} target="_blank" rel="noopener noreferrer">{article.headline}</a> : article.headline}</h3>
        <small>{[article.source, article.date && Number.isFinite(article.date.getTime()) ? article.date.toLocaleDateString() : ""].filter(Boolean).join(" · ")}</small>
      </article>; })}
    </div>
  </section>;
}

// Only visualize unambiguous percentages, retaining the original display value.
export function parseReportedPercent(value: unknown): number | null {
  if (typeof value !== "string" && typeof value !== "number") return null;
  const text = String(value).trim();
  if (!/^(?:\d+(?:\.\d*)?|\.\d+)\s*%?$/.test(text)) return null;
  const n = Number(text.replace(/%$/, "").trim());
  if (!Number.isFinite(n) || n < 0) return null;
  if (text.endsWith("%")) return n <= 100 ? n / 100 : null;
  // ESPN winPercent is a fraction when no percent sign is present.
  return n <= 1 ? n : null;
}
export function WinPercentStrip({ value, text }: { value: unknown; text: string }) {
  const fraction = parseReportedPercent(value);
  return <span className="smhui5-pct"><span>{text}</span>{fraction !== null ?
    <span className="smhui5-pct-track" aria-hidden="true"><span style={{ transform: `scaleX(${fraction})` }} /></span> : null}</span>;
}

// Display-level data map: PipelineHealth coverage counts and ModelValidation history,
// not a claim about private algorithms, fitting or exact backend execution order.
const layers = [
  ["Schedules", "Scheduled games and league coverage."],
  ["Predictions", "Reported prediction coverage and model estimates."],
  ["Sportsbook data", "Reported sportsbook game coverage."],
  ["Merged data", "Reported merged game counts in Pipeline Health."],
  ["Historical validation", "Graded results, probability calibration and sample sizes where available."],
] as const;
export function MethodologyStack() {
  const [open, setOpen] = useState(false);
  return <section className="smhui5-panel smhui5-method" aria-label="How to read the data">
    <div className="smhui5-head"><h2>Data and validation overview</h2><button type="button" aria-expanded={open} aria-controls="smhui5-method-layers" onClick={() => setOpen(v => !v)}>{open ? "Collapse" : "Explore layers"}</button></div>
    <p className="smhui5-note">Conceptual map of reported data categories, not an exact backend pipeline or model specification.</p>
    <div className="smhui5-method-body">
      <svg className="smhui5-stack" viewBox="0 0 180 252" aria-hidden="true" focusable="false">
        {[4, 3, 2, 1, 0].map(i => <g key={i} className="smhui5-layer" style={{ transform: `translateY(${open ? 14 + i * 43 : 69 + i * 9}px)` }}>
          <path d="M12 26 90 3 168 26 90 49Z" fill="currentColor" fillOpacity={.25 + (4-i)*.10} stroke="currentColor" />
          <path d="M12 26V34L90 57V49Z M90 49V57L168 34V26Z" fill="currentColor" fillOpacity=".30" stroke="currentColor" />
          {open ? <text x="90" y="31" textAnchor="middle" fill="var(--text-main, #fff)" fontSize="12">{i+1}</text> : null}
        </g>)}
      </svg>
      <ol id="smhui5-method-layers" hidden={!open}>{layers.map(([title, description]) => <li key={title}><strong>{title}</strong><span>{description}</span></li>)}</ol>
    </div>
    <p><a href="/model_validation.html">Model Validation</a></p>
  </section>;
}

const pageNotes: Record<string, string> = {
  "/": "The homepage summarizes available games and historical results. Check the individual league pages for details.",
  "/index.html": "The homepage summarizes available games and historical results. Check the individual league pages for details.",
  "/teams.html": "Choose a league, search for a team, and open the team card for available information.",
  "/players.html": "Choose a league and team to load the roster. Select a player for available profile information.",
  "/news.html": "The headline carousel follows your current league and search filters. Articles link to their original sources.",
  "/standings.html": "The percentage bars represent reported win percentages. The original standings and ranking order are unchanged.",
  "/games_today.html": "The selected date and league determine the displayed schedule. Use the hourly chart to narrow the visible games.",
  "/final_scores.html": "Use the date selection to browse available completed results.",
  "/live_scores.html": "Live score information depends on the reported feed and its refresh status.",
  "/injury_tracker.html": "Use the available injury status and league filters to narrow the displayed records.",
  "/mat.html": "Dashboard summaries use available historical records. Use the navigation shortcuts to open detailed pages.",
  "/bet_history.html": "Historical results depend on the selected filters and available graded records.",
  "/bet_history_daily.html": "Daily summaries are based on available historical records and selected dates.",
  "/pipeline_health.html": "Coverage counts and stage statuses describe reported pipeline health, not model accuracy.",
  "/model_validation.html": "Compare predicted probabilities against actual outcomes and consider the sample size.",
  "/methodology.html": "This page describes interpretation and validation. It does not publish model-specific fitting details.",
  "/about.html": "The site provides sports data and historical model analysis. Estimates are not guarantees.",
};
const sportPages = new Set(["nba", "ncaam", "wnba", "basketball", "baseball", "mlb", "nhl", "nfl", "ncaaf", "soccer", "ufc"].map(s => `/${s}_dashboard.html`));
export function PageContextPanel({ pathname }: { pathname: string }) {
  const note = pageNotes[pathname] ?? (sportPages.has(pathname) ? "Metrics describe the available league data. Historical charts appear only where the data supports them." : null);
  if (!note) return null;
  return <details key={pathname} className="smhui5-context"><summary>About this page</summary><p>{note}</p></details>;
}

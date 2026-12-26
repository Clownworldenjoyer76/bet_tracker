import { useEffect, useMemo, useState } from "react";
import "../styles/pages/mat.css";
import "../lib/shared/config.js";
import { loadAllLeagues } from "../lib/gamesTodayData";
import { loadCompletedBets, summarize, type NormalizedRow } from "../lib/betHistoryDailyData";
import AnimatedNumber from "../components/ui/AnimatedNumber";
import HistoryTrend, { historyDate, historyDays } from "../components/ui/HistoryTrend";
import "../components/ui/ui-history.css";

const links = [
  ["Daily Picks", "/the_picks.html"],
  ["Scores", "/live_scores.html"],
  ["Kelly", "/kelly_calculator.html"],
  ["Standings", "/standings.html"],
  ["Bet History", "/bet_history.html"],
  ["Games Today", "/games_today.html"],
] as const;

export default function MatDashboard() {
  const [history, setHistory] = useState<NormalizedRow[] | null>(null);
  const [historyStatus, setHistoryStatus] = useState("Loading completed history…");
  const [games, setGames] = useState<number | null>(null);
  const [gamesStatus, setGamesStatus] = useState("Loading today's games…");
  const [today] = useState(() => {
    const d = new Date();
    return [d.getFullYear(), String(d.getMonth()+1).padStart(2,"0"), String(d.getDate()).padStart(2,"0")].join("-");
  });
  useEffect(() => {
    const controller = new AbortController();
    loadCompletedBets(controller.signal).then(result => {
      if (controller.signal.aborted) return;
      if (result.kind === "loaded") { setHistory(result.graded); setHistoryStatus("Completed records returned by enabled sources. Individual source failures may reduce coverage."); }
      else setHistoryStatus(result.kind === "no-sources" ? "No completed-history sources enabled." : "Completed history unavailable.");
    }).catch(() => { if (!controller.signal.aborted) setHistoryStatus("Completed history unavailable."); });
    loadAllLeagues(today, controller.signal).then(results => {
      if (controller.signal.aborted) return;
      if (results.length) { setGames(results.reduce((sum, league) => sum + league.games.length, 0)); setGamesStatus("Count of games returned by enabled sources, not verified schedule coverage."); }
      else setGamesStatus("No game sources returned.");
    }).catch(() => { if (!controller.signal.aborted) setGamesStatus("Game data unavailable."); });
    return () => controller.abort();
  }, [today]);
  const recent = useMemo(() => {
    if (!history) return null;
    const dates = new Set(historyDays(history).slice(-7).map(day => day.date));
    return history.filter(row => dates.has(historyDate(row.game_date) ?? ""));
  }, [history]);
  const summary = useMemo(() => recent ? summarize(recent) : null, [recent]);
  return (
    <main className="smhui2-mat">
      <h1>Dashboard</h1>
      <section className="smhui2-card" aria-label="Overview metrics">
        <h2>Overview</h2>
        <div className="smhui2-metrics">
          <div className="smhui2-metric"><span>Games returned today ({today})</span><strong>{games === null ? "—" : <AnimatedNumber value={games} format={v => Math.round(v).toLocaleString()} />}</strong></div>
          <div className="smhui2-metric"><span>Completed records · latest 7 observed dates</span><strong>{recent === null ? "—" : <AnimatedNumber value={recent.length} format={v => Math.round(v).toLocaleString()} />}</strong></div>
          <div className="smhui2-metric"><span>W-L-P · same dates</span><strong>{summary?.record ?? "—"}</strong></div>
          <div className="smhui2-metric"><span>Win rate · same dates</span><strong>{summary?.winRate ?? "—"}</strong></div>
        </div>
        <p className="smhui2-note" role="status">{gamesStatus} {historyStatus}</p>
      </section>
      {history !== null && <HistoryTrend rows={history} maxDates={30} />}
      <section className="smhui2-card"><h2>Quick navigation</h2>
        <nav className="smhui2-shortcuts" aria-label="Dashboard shortcuts">
          {links.map(([label, href]) => <a key={href} href={href}>{label}</a>)}
        </nav>
      </section>
    </main>
  );
}

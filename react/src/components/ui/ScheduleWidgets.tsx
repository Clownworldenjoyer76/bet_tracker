// Adaptations of Lamplight booking-calendar / arrivals-hours / room-ring,
// Forma class-deck and Kiln status-pill; no demo data or additional fetches.
import { useEffect, useId, useMemo, useRef, useState } from "react";
import type { Game } from "../../lib/gamesTodayData";
import type { StatusMode } from "../../lib/injuryTrackerData";
import useAnimationActive from "./useAnimationActive";
import "./ui-schedule.css";

function localIso(d: Date) {
  return `${String(d.getFullYear()).padStart(4,"0")}-${String(d.getMonth()+1).padStart(2,"0")}-${String(d.getDate()).padStart(2,"0")}`;
}
function monthStart(value: string) {
  const d = /^\d{4}-\d{2}-\d{2}$/.test(value) ? new Date(value + "T12:00:00") : new Date();
  const safe = Number.isFinite(d.getTime()) && d.getFullYear() >= 100 && d.getFullYear() <= 9999 ? d : new Date();
  return new Date(safe.getFullYear(), safe.getMonth(), 1, 12);
}
export function ScheduleCalendar({ value, onChange, label }: {value:string; onChange:(value:string)=>void; label:string}) {
  const [month, setMonth] = useState(() => monthStart(value));
  const [open, setOpen] = useState(false);
  const toggle = useRef<HTMLButtonElement>(null);
  const id = useId();
  useEffect(() => { setMonth(monthStart(value)); }, [value]);
  const y = month.getFullYear(), m = month.getMonth();
  const lead = (month.getDay()+6)%7;
  const days = new Date(y,m+1,0,12).getDate();
  const today = localIso(new Date());
  function choose(date: string) { onChange(date); setOpen(false); toggle.current?.focus(); }
  function move(by:number) { setMonth(current => new Date(current.getFullYear(),current.getMonth()+by,1,12)); }
  return <div className="smhui4-calendar-wrap" data-open={open} onKeyDown={event => { if(event.key === "Escape" && open) { event.stopPropagation(); setOpen(false); toggle.current?.focus(); } }}>
    <button type="button" className="smhui4-button" ref={toggle} aria-expanded={open} aria-controls={id} onClick={()=>{ if(!open) setMonth(monthStart(value)); setOpen(!open); }}>{open ? "Close calendar" : "Calendar"}</button>
    {open && <section className="smhui4-panel smhui4-calendar" id={id} aria-label={label}>
      <div className="smhui4-head"><button type="button" className="smhui4-button" aria-label="Previous month" disabled={y<=100 && m===0} onClick={()=>move(-1)}>‹</button><strong aria-live="polite">{month.toLocaleDateString("en-US",{month:"long",year:"numeric"})}</strong><button type="button" className="smhui4-button" aria-label="Next month" disabled={y>=9999 && m===11} onClick={()=>move(1)}>›</button></div>
      <div className="smhui4-calendar-grid">
        {["Mon","Tue","Wed","Thu","Fri","Sat","Sun"].map(day=><span key={day} className="smhui4-weekday">{day}</span>)}
        {Array.from({length:lead},(_,i)=><span key={`blank-${i}`} aria-hidden="true" />)}
        {Array.from({length:days},(_,i)=>{const day=new Date(y,m,i+1,12); const iso=localIso(day); return <button type="button" key={iso} className="smhui4-day" aria-label={day.toLocaleDateString("en-US",{dateStyle:"full"})} aria-current={iso===today?"date":undefined} aria-pressed={iso===(value||today)} onClick={()=>choose(iso)}>{i+1}</button>;})}
      </div>
      <div className="smhui4-head"><span className="smhui4-note">Choose a date to load games.</span><button type="button" className="smhui4-button" onClick={()=>choose(today)}>Today</button></div>
    </section>}
  </div>;
}

// Existing loader displays time in the schedule's time zone. Exclude missing / malformed times.
export function gameHour(game: Game): number {
  const match = game.card?.time?.match(/^(\d{1,2}):(\d{2})\s+(AM|PM)$/i);
  if (!match) return -1;
  const hour=Number(match[1]), minute=Number(match[2]);
  if(hour<1 || hour>12 || minute>59) return -1;
  return hour%12+(match[3].toUpperCase()==="PM"?12:0);
}
function hourLabel(hour:number) { return hour<0?"TBD":`${hour%12||12} ${hour<12?"AM":"PM"}`; }
export function HourlyGames({games, selected, onSelect}:{games:Game[]; selected:number|null;onSelect:(value:number|null)=>void}) {
  const counts = useMemo(()=>{const map=new Map<number,number>(); for(const game of games){const h=gameHour(game);map.set(h,(map.get(h)||0)+1);} return map;},[games]);
  const hours=[...counts.keys()].sort((a,b)=>(a<0?24:a)-(b<0?24:b));
  const max=Math.max(1,...counts.values());
  return <section className="smhui4-panel smhui4-hours" aria-label="Games by starting hour">
    <div className="smhui4-head"><div><strong>Games by starting hour</strong><div className="smhui4-note">ET · {games.length} listed games · select an hour to filter</div></div><button type="button" className="smhui4-button" aria-pressed={selected===null} onClick={()=>onSelect(null)}>All hours</button></div>
    <div className="smhui4-bars">{hours.map(h=><button key={h} type="button" className="smhui4-bar" aria-label={`${hourLabel(h)}: ${counts.get(h)} games`} aria-pressed={selected===h} onClick={()=>onSelect(selected===h?null:h)}><span>{counts.get(h)}</span><span className="smhui4-bar-track"><span style={{height:`${100*(counts.get(h)||0)/max}%`}} /></span><span>{hourLabel(h)}</span></button>)}</div>
    {selected!==null && <div className="smhui4-note" role="status">Showing {counts.get(selected)||0} games · {hourLabel(selected)}</div>}
  </section>;
}

function easternClock() {
  const parts=new Intl.DateTimeFormat("en-US",{timeZone:"America/New_York",year:"numeric",month:"2-digit",day:"2-digit",hour:"2-digit",minute:"2-digit",hourCycle:"h23"}).formatToParts(new Date());
  const read=(key:string)=>parts.find(part=>part.type===key)?.value||"";
  return {date:`${read("year")}-${read("month")}-${read("day")}`,minute:Number(read("hour"))*60+Number(read("minute"))};
}
export function UpcomingGameDeck({games,date,tz}:{games:Game[];date:string;tz:string}) {
  const root=useRef<HTMLDivElement>(null);
  const active=useAnimationActive(root);
  const [clock,setClock]=useState(easternClock);
  const [index,setIndex]=useState(0);
  const touch=useRef<{x:number;y:number}|null>(null);
  useEffect(()=>{if(!active)return; const update=()=>setClock(easternClock());update();const timer=window.setInterval(update,30000);return()=>window.clearInterval(timer);},[active]);
  const next=useMemo(()=>date===clock.date?games.filter(g=>gameHour(g)>=0&&g.sortTime>=clock.minute&&g.sortTime<1440).slice().sort((a,b)=>a.sortTime-b.sortTime):[],[games,date,clock]);
  const i=Math.min(index,Math.max(0,next.length-1));
  const game=next[i];
  const move=(by:number)=>setIndex(Math.max(0,Math.min(next.length-1,i+by)));
  // Keep the observer mounted even when no upcoming time is available.
  return <div ref={root} className={game?"smhui4-deck":""}>
    {game && <section aria-label="Upcoming scheduled games">
      <div className="smhui4-head"><strong>Up next</strong><span className="smhui4-note">{i+1} / {next.length} · scheduled today</span></div>
      <div className="smhui4-deck-stack" data-depth={Math.min(2,next.length-1-i)} onTouchStart={e=>{const t=e.touches[0];touch.current=t?{x:t.clientX,y:t.clientY}:null;}} onTouchCancel={()=>{touch.current=null;}} onTouchEnd={e=>{const start=touch.current,t=e.changedTouches[0];touch.current=null;if(!start||!t)return;const dx=t.clientX-start.x,dy=t.clientY-start.y;if(Math.abs(dx)>45&&Math.abs(dx)>Math.abs(dy)*1.5)move(dx<0?1:-1);}}>
        <article className="smhui4-deck-card" aria-live="polite" key={`${game.league}-${game.sortTime}-${game.title}-${i}`} data-active={active}>
          <span className="smhui4-note">{game.displayLeague} · {game.card?.time} {tz}</span>
          <strong>{game.sport==="mma"?game.title:[game.card?.away,game.card?.home].filter(Boolean).join(" @ ")||game.title}</strong>
        </article>
      </div>
      <div className="smhui4-head"><button type="button" className="smhui4-button" disabled={i===0} onClick={()=>move(-1)}>‹ Previous</button><a href="/games_today.html">All games</a><button type="button" className="smhui4-button" disabled={i>=next.length-1} onClick={()=>move(1)}>Next ›</button></div>
      <span className="smhui4-note">Based on scheduled start times, not live game status.</span>
    </section>}
  </div>;
}

export type InjuryCounts={out:number;questionable:number;dtd:number;other:number};
export function InjuryRing({counts,selected,onSelect}:{counts:InjuryCounts;selected:StatusMode;onSelect:(mode:StatusMode)=>void}) {
  const total=counts.out+counts.questionable+counts.dtd+counts.other;
  const groups=[{key:"out",label:"Out",count:counts.out,color:"var(--accent-red,#e5484d)"},{key:"questionable",label:"Questionable / Doubtful",count:counts.questionable,color:"var(--accent-yellow,#dba323)"},{key:"dtd",label:"Day-to-day",count:counts.dtd,color:"var(--accent-blue,#3291ff)"},{key:"other",label:"Other / unclassified",count:counts.other,color:"var(--text-muted,#8993a4)"}] as const;
  let offset=0;
  return <section className="smhui4-panel" aria-label="Injury status breakdown"><div className="smhui4-head"><div><strong>Injury status breakdown</strong><div className="smhui4-note">All statuses matching league and search filters · records loaded</div></div><button type="button" className="smhui4-button" aria-pressed={selected==="all"} onClick={()=>onSelect("all")}>All statuses</button></div>
    <div className="smhui4-ring-layout"><svg viewBox="0 0 150 150" role="img" aria-label={`${total} injury records: ${groups.map(g=>`${g.label} ${g.count}`).join(", ")}`}><circle cx="75" cy="75" r="59" stroke="currentColor" strokeOpacity=".12" strokeWidth="13" fill="none"/>{groups.map(g=>{const length=total?g.count/total*100:0;const start=offset;offset+=length;return length>0?<circle key={g.key} cx="75" cy="75" r="59" pathLength="100" stroke={g.color} strokeDasharray={`${length} ${100-length}`} strokeDashoffset={-start} strokeWidth="13" fill="none" transform="rotate(-90 75 75)"/>:null;})}<text x="75" y="74" textAnchor="middle" fontSize="26" fontWeight="700" fill="currentColor">{total}</text><text x="75" y="91" textAnchor="middle" fontSize="10" fill="currentColor">records</text></svg>
      <div className="smhui4-ring-legend">{groups.map(g=>g.key==="other"?<div key={g.key} className="smhui4-legend-row"><i style={{background:g.color}}/>{g.label}<b>{g.count}</b></div>:<button type="button" key={g.key} className="smhui4-button smhui4-legend-row" aria-pressed={selected===g.key} onClick={()=>onSelect(g.key)}><i style={{background:g.color}}/>{g.label}<b>{g.count}</b></button>)}</div>
    </div></section>;
}

export function LiveRefreshPill({loading,failed,updated,live,enabled}:{loading:boolean;failed:number;updated:string;live:number;enabled:number}) {
  const ref=useRef<HTMLDivElement>(null);
  const active=useAnimationActive(ref);
  const tone=loading?"loading":failed?"warning":enabled&&updated?"ready":"idle";
  return <div ref={ref} className="smhui4-live-pill" data-tone={tone} data-active={active} role="status"><span className="smhui4-live-dot" aria-hidden="true"/><span>{loading?"Refreshing scores":failed?`${failed} league${failed===1?"":"s"} failed`:!enabled?"No score leagues enabled":updated?`${live} reported live · ${updated}`:"Waiting for scores"}</span></div>;
}

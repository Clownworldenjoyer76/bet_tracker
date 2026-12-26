// Tally-inspired search, using only links in the existing navigation. No new permissions or routes.
import { useEffect, useId, useRef, useState } from "react";
import "./ui-command.css";

type Entry = { label: string; href: string; group: string };
const excluded = new Set(["/manual_data.html", "/manual_venue_data.html", "/pipeline_health.html", "/mat.html"]);
function collect(allowed: ReadonlySet<string>): Entry[] {
  const entries = new Map<string, Entry>();
  const host = document.getElementById("nav-placeholder");
  if (!host) return [];
  for (const anchor of host.querySelectorAll<HTMLAnchorElement>(".nav-links a[href]")) {
    if (anchor.closest('[hidden],[aria-hidden="true"], [inert]') || anchor.hasAttribute("download") || (anchor.target && anchor.target !== "_self")) continue;
    const dropdown = anchor.closest(".nav-dropdown");
    const toggle = dropdown?.querySelector<HTMLElement>(":scope > .nav-dropdown-toggle");
    if (toggle?.dataset.page === "admin") continue;
    let url: URL;
    try { url = new URL(anchor.href, window.location.href); } catch { continue; }
    if (url.origin !== window.location.origin || !allowed.has(url.pathname) || excluded.has(url.pathname)) continue;
    const href = url.pathname + url.search + url.hash;
    const label = (anchor.innerText || anchor.textContent || "").replace(/[▾›]/g, "").trim().replace(/\s+/g, " ");
    if (!label || entries.has(href)) continue;
    const group = (toggle?.textContent || "").replace(/[▾›]/g, "").trim().replace(/\s+/g, " ");
    entries.set(href, { label, href, group });
  }
  return Array.from(entries.values());
}
export default function SiteCommandPalette({ routes }: { routes: ReadonlySet<string> }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const input = useRef<HTMLInputElement>(null);
  const [entries, setEntries] = useState<Entry[]>([]);
  const [query, setQuery] = useState("");
  const id = useId();
  function open() {
    if (!dialog.current || dialog.current.open || document.querySelector("dialog[open]")) return;
    setEntries(collect(routes));
    setQuery("");
    dialog.current.showModal();
    input.current?.focus();
  }
  useEffect(() => {
    function shortcut(e: KeyboardEvent) {
      if (!(e.ctrlKey || e.metaKey) || e.altKey || e.shiftKey || e.key.toLowerCase() !== "k" || e.repeat || e.defaultPrevented) return;
      if (e.target instanceof HTMLElement && (e.target.isContentEditable || e.target.closest("input, textarea, select"))) return;
      if (document.querySelector("dialog[open]")) return;
      e.preventDefault();
      open();
    }
    window.addEventListener("keydown", shortcut);
    return () => window.removeEventListener("keydown", shortcut);
  }, [routes]);
  const words = query.toLowerCase().trim().split(/\s+/).filter(Boolean);
  const filtered = entries.filter(e => words.every(word => `${e.label} ${e.group} ${e.href}`.toLowerCase().includes(word)));
  return <div className="smhui3-search-wrap">
    <button type="button" className="smhui3-search-trigger" onClick={open} aria-haspopup="dialog" aria-keyshortcuts="Control+K Meta+K">Search pages <kbd>Ctrl / ⌘ K</kbd></button>
    <dialog ref={dialog} className="smhui3-command" aria-labelledby={id + "-title"} onClose={() => setQuery("")}>
      <div className="smhui3-command-head"><h2 id={id + "-title"}>Search pages</h2><button type="button" onClick={() => dialog.current?.close()} aria-label="Close search">Close</button></div>
      <label htmlFor={id + "-input"}>Find a page</label>
      <input ref={input} id={id + "-input"} value={query} onChange={e => setQuery(e.target.value)} placeholder="Search existing navigation…" type="search" autoComplete="off" />
      <p role="status" className="smhui3-command-status">{filtered.length} {filtered.length === 1 ? "page" : "pages"}</p>
      {!entries.length && <p>Navigation is not available yet. Close and reopen search after the menu loads.</p>}
      <ul className="smhui3-command-list">{filtered.map(e => <li key={e.href}>
        <a href={e.href} onClick={event => { if (!event.ctrlKey && !event.metaKey && !event.shiftKey && !event.altKey) dialog.current?.close(); }}><span>{e.label}</span>{e.group && <small>{e.group}</small>}</a>
      </li>)}</ul>
      <p className="smhui3-command-status">Tab to a result, Enter to open, Esc to close.</p>
    </dialog>
  </div>;
}

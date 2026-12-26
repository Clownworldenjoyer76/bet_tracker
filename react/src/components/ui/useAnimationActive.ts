// Adapted from Lamplight use-active: animate only on screen in a visible tab.
// Share the observer across dashboard metrics rather than creating one per number.
import { useEffect, useState, useSyncExternalStore } from "react";
import type { RefObject } from "react";
const listeners = new Set<() => void>();
const notifyVisibility = () => listeners.forEach(notify => notify());
const subscribe = (notify: () => void) => {
  if (!listeners.size) document.addEventListener("visibilitychange", notifyVisibility);
  listeners.add(notify);
  return () => {
    listeners.delete(notify);
    if (!listeners.size) document.removeEventListener("visibilitychange", notifyVisibility);
  };
};
const observed = new Map<Element, Set<(visible: boolean) => void>>();
let observer: IntersectionObserver | null = null;
function watch(el: Element, notify: (visible: boolean) => void) {
  if (typeof IntersectionObserver === "undefined") { notify(true); return () => {}; }
  observer ??= new IntersectionObserver(entries => {
    for (const entry of entries) observed.get(entry.target)?.forEach(callback => callback(entry.isIntersecting));
  });
  let callbacks = observed.get(el);
  if (!callbacks) { callbacks = new Set(); observed.set(el, callbacks); observer.observe(el); }
  callbacks.add(notify);
  return () => {
    const current = observed.get(el);
    current?.delete(notify);
    if (!current?.size) { observer?.unobserve(el); observed.delete(el); }
    if (!observed.size) { observer?.disconnect(); observer = null; }
  };
}
export default function useAnimationActive(ref: RefObject<Element | null>): boolean {
  const [visible, setVisible] = useState(false);
  const tab = useSyncExternalStore(subscribe, () => !document.hidden, () => false);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    return watch(el, setVisible);
  }, [ref]);
  return visible && tab;
}

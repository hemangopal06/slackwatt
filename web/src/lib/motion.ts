import { type RefObject, useEffect, useLayoutEffect, useRef, useState } from "react";

/** Everything above this height of the window counts as reached, also what a jump has skipped. */
const reached = (height: number) => ({ rootMargin: `1000000px 0px -${100 * (1 - height)}% 0px` });

/**
 * Plays an element's entrance once, when its top first rises above `height` of the window. The
 * stylesheet does the moving: `data-enter` is "wait" at the start and "go" on the way to the
 * finished state. That state is also what shows with reduced motion, in print, or without this hook.
 */
export function useEntrance(ref: RefObject<HTMLElement | null>, height = 0.85) {
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    el.dataset.enter = "wait";
    const watch = new IntersectionObserver(([seen]) => {
      if (!seen.isIntersecting) return;
      el.dataset.enter = "go";
      watch.disconnect();
    }, reached(height));
    watch.observe(el);
    return () => watch.disconnect();
  }, [ref, height]);
}

/** How many of an element's children have risen above `height` of the window. Calls back on change. */
export function useReading(ref: RefObject<HTMLElement | null>, height: number, tell: (n: number) => void) {
  const latest = useRef(tell);
  latest.current = tell;
  useEffect(() => {
    const items = [...(ref.current?.children ?? [])];
    const above = new Set<Element>();
    const watch = new IntersectionObserver((seen) => {
      for (const s of seen) above[s.isIntersecting ? "add" : "delete"](s.target);
      latest.current(above.size);
    }, reached(height));
    for (const item of items) watch.observe(item);
    return () => watch.disconnect();
  }, [ref, height]);
}

const easeInOut = (k: number) => (k < 0.5 ? 8 * k ** 4 : 1 - (2 - 2 * k) ** 4 / 2);

/** Follows `target`, taking `ms` to get there, or no time at all when less motion is wanted. */
export function useTween(target: number, ms: number): number {
  const [now, setNow] = useState(target);
  const last = useRef(target);
  useEffect(() => {
    const from = last.current;
    if (from === target) return;
    const calm = matchMedia("(prefers-reduced-motion: reduce)").matches;
    let start = 0;
    let frame = requestAnimationFrame(function tick(t) {
      start ||= t;
      const k = calm ? 1 : Math.min(1, (t - start) / ms);
      last.current = from + (target - from) * easeInOut(k);
      setNow(last.current);
      if (k < 1) frame = requestAnimationFrame(tick);
    });
    return () => cancelAnimationFrame(frame);
  }, [target, ms]);
  return now;
}

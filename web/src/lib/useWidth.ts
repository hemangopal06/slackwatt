import { type RefObject, useLayoutEffect, useState } from "react";

/** Width of an element in CSS pixels, so that charts draw at real size and text never shrinks. */
export function useWidth(ref: RefObject<Element | null>, initial: number): number {
  const [width, setWidth] = useState(initial);
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    const read = () => setWidth(Math.max(260, Math.round(el.getBoundingClientRect().width)));
    read();
    const watch = new ResizeObserver(read);
    watch.observe(el);
    return () => watch.disconnect();
  }, [ref]);
  return width;
}

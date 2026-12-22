import { type ReactNode, useLayoutEffect, useRef, useState } from "react";

/** Unfolds its content when opened, and removes it once it has folded away. */
export function Fold({ open, children }: { open: boolean; children: ReactNode }) {
  const ref = useRef<HTMLDivElement>(null);
  const [kept, setKept] = useState(open);
  if (open && !kept) setKept(true);
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    let turned = false;
    el.dataset.moving = "";
    // There is nothing to wait for with reduced motion, and the content then goes at once.
    Promise.allSettled(el.getAnimations().map((a) => a.finished)).then(() => {
      if (turned) return;
      delete el.dataset.moving;
      if (!open) setKept(false);
    });
    return () => {
      turned = true;
    };
  }, [open, kept]);
  return kept ? (
    <div ref={ref} className="fold" data-open={open} inert={!open}>
      <div>{children}</div>
    </div>
  ) : null;
}

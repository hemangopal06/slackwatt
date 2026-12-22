import { type ReactNode, useRef } from "react";
import { useEntrance } from "../lib/motion";

/** A section's title. The wire above it hangs slack until the reader arrives, then pulls taut. */
export function Opening({ title, children }: { title: string; children?: ReactNode }) {
  const ref = useRef<HTMLElement>(null);
  useEntrance(ref);
  return (
    <header ref={ref} className="opening">
      <svg className="wire" viewBox="0 0 1000 40" preserveAspectRatio="none" aria-hidden="true">
        <path d="M0 0C300 53 700 53 1000 0" />
      </svg>
      <h2>{title}</h2>
      {children && <p>{children}</p>}
    </header>
  );
}

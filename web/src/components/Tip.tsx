import type { ReactNode } from "react";

/**
 * A readout beside a mark, `x` of the way across its chart. It slides from opening rightwards at
 * the left edge to opening leftwards at the right edge, so it never sticks out of the chart.
 */
export function Tip(props: { x: number; top: number; above?: boolean; children: ReactNode }) {
  const share = `${100 * props.x}%`;
  return (
    <div
      className="tip"
      style={{ left: share, top: props.top, translate: `-${share} ${props.above ? "-100%" : "0"}` }}
    >
      {props.children}
    </div>
  );
}

import { type PointerEvent, useState } from "react";

/**
 * Which mark of a chart the pointer is on. A mouse only has to pass over it. A finger touches it,
 * can slide along, and clears the readout when it lifts.
 */
export function useProbe(find: (x: number, y: number, box: DOMRect) => number | undefined) {
  const [at, setAt] = useState<number>();
  const read = (e: PointerEvent) => {
    const box = e.currentTarget.getBoundingClientRect();
    setAt(find(e.clientX - box.left, e.clientY - box.top, box));
  };
  const clear = () => setAt(undefined);
  const on = { onPointerDown: read, onPointerMove: read, onPointerLeave: clear, onPointerCancel: clear };
  return [at, on] as const;
}

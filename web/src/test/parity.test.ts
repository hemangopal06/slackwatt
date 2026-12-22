import { describe, expect, it } from "vitest";
import { headroom } from "../lib/headroom";
import { digest, type Entry, firstBroken } from "../lib/ledger";
import parity from "./parity.json";

describe("the browser agrees with Python", () => {
  it.each(parity.headroom.map((c, i) => [i, c] as const))("headroom case %i", (_, c) => {
    const h = headroom(c.slack, c.rho, c.called ?? c.slack, c.v);
    [h.load, h.curtailed, h.exceeded, h.hoursCalled].forEach((x, i) => {
      expect(x).toBeCloseTo(c.want[i], 9);
    });
  });

  it("recomputes Python's ledger hashes", async () => {
    const book = parity.ledger as unknown as Entry[];
    expect(await digest(book[1])).toBe(book[1].hash);
    expect(await firstBroken(book)).toBe(-1);
  });

  it("notices an edited forecast", async () => {
    const book = structuredClone(parity.ledger) as unknown as Entry[];
    book[0].b = { z: [1, 6], a: 'x"y/\\z' };
    expect(await firstBroken(book)).toBe(0);
  });
});

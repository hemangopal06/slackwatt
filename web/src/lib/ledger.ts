/** Re-checks the forecast ledger in the visitor's browser. Mirrors src/slackwatt/ledger.py. */

export type Json = string | number | boolean | null | Json[] | { [k: string]: Json };
export type Entry = { [k: string]: Json };

export const GENESIS = "0".repeat(64);

/** Same bytes as Python's json.dumps(sort_keys=True, separators=(",", ":")) for ASCII data. */
export function canonical(v: Json): string {
  if (Array.isArray(v)) return `[${v.map(canonical).join(",")}]`;
  if (v !== null && typeof v === "object") {
    const body = Object.keys(v)
      .sort()
      .map((k) => `${JSON.stringify(k)}:${canonical(v[k])}`);
    return `{${body.join(",")}}`;
  }
  return JSON.stringify(v);
}

export async function digest(entry: Entry): Promise<string> {
  const { hash: _, ...body } = entry;
  const bytes = new TextEncoder().encode(canonical(body));
  const sum = await crypto.subtle.digest("SHA-256", bytes);
  return [...new Uint8Array(sum)].map((b) => b.toString(16).padStart(2, "0")).join("");
}

/** Index of the first broken entry, or -1 when the whole chain holds. */
export async function firstBroken(entries: Entry[]): Promise<number> {
  let prev = GENESIS;
  for (let i = 0; i < entries.length; i++) {
    if (entries[i].prev !== prev || (await digest(entries[i])) !== entries[i].hash) return i;
    prev = entries[i].hash as string;
  }
  return -1;
}

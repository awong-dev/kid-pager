/** "Ring pager": the order call and the status derived from a `cmd` message's pager delivery
 * (docs/PROTOCOL.md §3.2 `cmd.ring`). */

import { api } from "./api";
import { formatClock, tsToMillis } from "./time";
import type { DeliveryDoc, MessageDoc } from "./types";

/** A ring order still `queued` or `sent` this long after creation was never delivered. */
export const RING_TTL_MS = 5 * 60 * 1000;

export const RING_MAX_S = 120;

export interface RingResponse {
  requestId: string;
  coalesced: boolean;
  online: boolean;
}

/** `s` seconds of ringing (`0` stops). */
export function ringPager(alias: string, s: number): Promise<RingResponse> {
  return api.post<RingResponse>(`/conversations/${encodeURIComponent(alias)}/ring`, { s });
}

export type RingState =
  | "waiting"
  | "undelivered"
  | "ringing"
  | "unanswered"
  | "found"
  | "stopped"
  | "hidden";

export interface RingStatus {
  state: RingState;
  /** The state as a short phrase ("found at 10:42"); empty when hidden. */
  text: string;
  /** True for a stop order (`s:0`). */
  isStop: boolean;
}

type RingDoc = Pick<MessageDoc, "kind" | "cmd" | "deliveries" | "createdAt" | "ts">;

export function isRingDoc(m: Pick<MessageDoc, "kind" | "cmd">): boolean {
  return m.kind === "cmd" && typeof m.cmd?.ring?.s === "number";
}

function pagerDelivery(m: Pick<MessageDoc, "deliveries">): DeliveryDoc | undefined {
  const all = Object.values(m.deliveries ?? {});
  return all.find((d) => d.kind === "pager") ?? all[0];
}

/** Status of one ring order at `nowMs`. */
export function ringStatus(m: RingDoc, nowMs: number): RingStatus {
  const s = m.cmd?.ring?.s ?? 0;
  const isStop = s === 0;
  const d = pagerDelivery(m);
  const make = (state: RingState, text: string): RingStatus => ({ state, text, isStop });
  if (d?.state === "failed" && d.error === "superseded") return make("hidden", "");
  const createdMs = tsToMillis(m.createdAt) ?? (m.ts ? m.ts * 1000 : nowMs);
  switch (d?.state) {
    case undefined:
    case "queued":
    case "sent":
      return nowMs - createdMs < RING_TTL_MS
        ? make("waiting", "waiting for pager")
        : make("undelivered", "not delivered");
    case "read":
      return make("found", `found at ${formatClock((d.readTs ?? 0) * 1000)}`);
    case "shown": {
      if (isStop) return make("stopped", "stopped");
      const endMs = (d.shownTs ?? 0) * 1000 + s * 1000;
      return nowMs < endMs ? make("ringing", "ringing") : make("unanswered", "rang, nobody answered");
    }
    default:
      return make("undelivered", "not delivered");
  }
}

/** Status of the newest visible ring order among `rows` (any order). */
export function latestRingStatus(
  rows: Array<RingDoc & Pick<MessageDoc, "seq">>,
  nowMs: number
): RingStatus | null {
  const sorted = rows.filter(isRingDoc).sort((a, b) => b.seq - a.seq);
  for (const m of sorted) {
    const st = ringStatus(m, nowMs);
    if (st.state !== "hidden") return st;
  }
  return null;
}

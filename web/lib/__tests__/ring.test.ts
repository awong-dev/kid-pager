import { describe, expect, it } from "vitest";

import { latestRingStatus, ringStatus } from "@/lib/ring";
import type { DeliveryDoc, MessageDoc } from "@/lib/types";

const T0 = 1_700_000_000;
const NOW = T0 * 1000;

function delivery(over: Partial<DeliveryDoc>): DeliveryDoc {
  return {
    kind: "pager",
    state: "queued",
    attempts: 0,
    externalId: null,
    error: null,
    sentTs: null,
    shownTs: null,
    readTs: null,
    ...over,
  };
}

function ring(s: number, d: Partial<DeliveryDoc>, ageS = 10, seq = 1) {
  return {
    seq,
    kind: "cmd" as const,
    cmd: { ring: { s } },
    ts: T0 - ageS,
    createdAt: null,
    deliveries: { d1: delivery(d) } as MessageDoc["deliveries"],
  };
}

describe("ringStatus", () => {
  it("waits, then gives up after 5 minutes", () => {
    expect(ringStatus(ring(120, { state: "queued" }), NOW).text).toBe("waiting for pager");
    expect(ringStatus(ring(120, { state: "sent" }, 299), NOW).text).toBe("waiting for pager");
    expect(ringStatus(ring(120, { state: "sent" }, 300), NOW).text).toBe("not delivered");
  });
  it("rings until shownTs + s", () => {
    const d = { state: "shown" as const, shownTs: T0 - 30 };
    expect(ringStatus(ring(120, d), NOW).state).toBe("ringing");
    expect(ringStatus(ring(120, { ...d, shownTs: T0 - 121 }), NOW)).toMatchObject({
      state: "unanswered",
      text: "rang, nobody answered",
    });
  });
  it("reports a key press with the read time", () => {
    const st = ringStatus(ring(120, { state: "read", shownTs: T0 - 50, readTs: T0 - 20 }), NOW);
    expect(st.state).toBe("found");
    expect(st.text).toMatch(/^found at /);
  });
  it("treats a shown stop as stopped", () => {
    expect(ringStatus(ring(0, { state: "shown", shownTs: T0 - 5 }), NOW)).toMatchObject({
      state: "stopped",
      isStop: true,
    });
  });
  it("hides a superseded order", () => {
    expect(ringStatus(ring(120, { state: "failed", error: "superseded" }), NOW).state).toBe("hidden");
    expect(ringStatus(ring(120, { state: "failed", error: "x" }), NOW).state).toBe("undelivered");
  });
});

describe("latestRingStatus", () => {
  it("takes the highest seq that is visible and ignores other messages", () => {
    const rows = [
      ring(120, { state: "read", readTs: T0 - 100 }, 200, 1),
      ring(120, { state: "failed", error: "superseded" }, 100, 3),
      ring(120, { state: "shown", shownTs: T0 - 5 }, 50, 2),
      { ...ring(0, {}), kind: "text" as const, seq: 9, cmd: null },
    ];
    expect(latestRingStatus(rows, NOW)?.state).toBe("ringing");
    expect(latestRingStatus([], NOW)).toBeNull();
  });
});

import { describe, expect, it } from "vitest";

import { scheduleLines } from "@/components/BridgeCarrierBlock";
import { autoConfirmText } from "@/components/FamilySettingsSection";
import { autoStatusLine, packKnownTexts } from "@/components/BridgeTopups";
import type { AutoTopupStatus, CarrierView } from "@/lib/types";

const base: AutoTopupStatus = {
  enabled: true,
  available: true,
  unavailableReason: null,
  active: true,
  paused: false,
  pausedAt: null,
  heldReason: null,
  retryAt: null,
  cap: 3,
  usedAuto: 1,
  canResume: true,
};

describe("autoStatusLine", () => {
  it("is empty for a relay without the block", () => {
    expect(autoStatusLine(undefined)).toBeNull();
    expect(autoStatusLine(undefined, true)).toBeNull();
  });
  it("says why it is unavailable", () => {
    const a = { ...base, available: false, active: false, unavailableReason: "automatic top-up is not verified for US Mobile yet" };
    expect(autoStatusLine(a)).toBe("Automatic top-up unavailable: automatic top-up is not verified for US Mobile yet.");
  });
  it("says nothing when disabled and unavailable", () => {
    expect(autoStatusLine({ ...base, enabled: false, available: false, active: false })).toBeNull();
  });
  it("describes pauses, in compact mode too", () => {
    const p = { ...base, paused: true, active: false, heldReason: "paused_failed" };
    expect(autoStatusLine(p)).toBe("Automatic top-up paused: the last three failed.");
    expect(autoStatusLine(p, true)).toBe("Automatic top-up paused: the last three failed.");
    expect(autoStatusLine({ ...p, heldReason: "paused_unconfirmed" })).toContain("no clear reply");
  });
  it("covers retry, limit and active", () => {
    expect(autoStatusLine({ ...base, heldReason: "failed", retryAt: "2026-01-01T10:00:00Z" })).toMatch(/^Automatic top-up retries after /);
    expect(autoStatusLine({ ...base, heldReason: "limit", usedAuto: 3 })).toBe("Automatic top-ups for this month are used (3 of 3).");
    expect(autoStatusLine(base)).toBe("Automatic top-up is on (1 of 3 this month).");
  });
  it("shows only the paused line when compact", () => {
    expect(autoStatusLine(base, true)).toBeNull();
    expect(autoStatusLine({ ...base, heldReason: "limit" }, true)).toBeNull();
  });
  it("is empty when off", () => {
    expect(autoStatusLine({ ...base, enabled: false, active: false })).toBeNull();
  });
});

describe("packKnownTexts", () => {
  it("hides unknown sizes and tolerates the old shape", () => {
    expect(packKnownTexts({ texts: 100 })).toBe(100);
    expect(packKnownTexts({ texts: 100, textsKnown: true })).toBe(100);
    expect(packKnownTexts({ texts: null, textsKnown: false })).toBeNull();
    expect(packKnownTexts({ texts: 100, textsKnown: false })).toBeNull();
  });
});

describe("autoConfirmText", () => {
  it("names the charge and the cap", () => {
    expect(autoConfirmText({ mode: "unlimited", perMonth: 1 })).toContain("charges the carrier account");
    expect(autoConfirmText({ mode: "unlimited", perMonth: 1 })).toContain("at most 3 a month");
    expect(autoConfirmText({ mode: "limited", perMonth: 5 })).toContain("at most 5 a month");
  });
});

describe("scheduleLines", () => {
  const c = { nextCheckAt: null, renewalDay: null } as CarrierView;
  it("is empty when the fields are absent or null", () => {
    expect(scheduleLines({} as CarrierView)).toEqual([]);
    expect(scheduleLines(c)).toEqual([]);
  });
  it("lists renewal day and next check", () => {
    const l = scheduleLines({ ...c, nextCheckAt: 1_800_000_000, renewalDay: 14 });
    expect(l).toHaveLength(2);
    expect(l[1]).toBe("Plan renews around day 14");
  });
});

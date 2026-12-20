import { describe, expect, it } from "vitest";
import { CSV_HEADER, gaugeMa, gaugeSummary, measuredAvgMa, measuredMah, toCsv, voltageSource, type BatteryModel, type BatterySample } from "../batteryModel";

const model = {
  capacityMah: 1000, sleep_mA: 0, rail_mA: 0, modemIdle_mA: 0, modemOff_mA: 0, modemSearch_mA: 0, gnss_mA: 0,
  radioEvent_mAh: 0, connect_mAh: 0, fullRefresh_mAh: 0, partialRefresh_mAh: 0,
  awake_mA: { timer: 0, attn: 0, hot: 0, ui: 0, modem: 0, fetch: 0 },
} as unknown as BatteryModel;

describe("battery CSV", () => {
  it("puts the fuel gauge columns between shakePendingS and model_mAh", () => {
    const cols = CSV_HEADER.split(",");
    expect(cols.slice(-9)).toEqual([
      "shakePendingS", "socPct", "crateMilli", "chargeState", "pings", "resumes", "gauge_mA", "measured_mAh", "model_mAh",
    ]);
  });

  it("writes socPct with 3 decimals and leaves absent fields empty", () => {
    const base: BatterySample = { ts: 1, session: "s", hasBs: false } as BatterySample;
    const withGauge = toCsv(
      [{ ...base, socRaw: 25600 + 128, crateMilli: -1500, chargeState: 0, pings: 4, resumes: 2 }],
      model,
    ).split("\n")[1].split(",");
    const idx = CSV_HEADER.split(",").indexOf("socPct");
    expect(withGauge.slice(idx, idx + 7)).toEqual(["100.500", "-1500", "0", "4", "2", "15.0", ""]);
    const without = toCsv([base], model).split("\n")[1].split(",");
    expect(without.slice(idx, idx + 7)).toEqual(["", "", "", "", "", "", ""]);
    expect(without.length).toBe(CSV_HEADER.split(",").length);
  });

  const mk = (sq: number, soc: number, over: Partial<BatterySample> = {}): BatterySample =>
    ({ ts: 1000 + sq * 3600, session: "a", sq, hasBs: true, dtS: 3600, socRaw: soc * 256, chargeState: 0, ...over }) as BatterySample;
  const measuredCol = (rows: BatterySample[]) => {
    const i = CSV_HEADER.split(",").indexOf("measured_mAh");
    return toCsv(rows, model).split("\n").slice(1).map((l) => l.split(",")[i]);
  };

  it("names the voltage source from the gauge fields", () => {
    const plain = { ts: 1, session: "s", hasBs: false, battMv: 3900 } as BatterySample;
    expect(voltageSource([])).toBe("modem");
    expect(voltageSource([plain])).toBe("modem");
    expect(voltageSource([plain, { ...plain, socRaw: 25600 }])).toBe("gauge");
  });

  it("computes gauge mA and measured mAh", () => {
    expect(gaugeMa({ crateMilli: -1500 } as BatterySample, model)).toBeCloseTo(15);
    expect(gaugeMa({} as BatterySample, model)).toBeNull();
    expect(measuredMah(mk(1, 80), mk(2, 79), model)).toBeCloseTo(10);
    expect(measuredMah(mk(1, 80), mk(2, 80.5), model)).toBeCloseTo(-5);
    expect(measuredAvgMa(10, 3600)).toBeCloseTo(10);
    expect(measuredAvgMa(10, 0)).toBeNull();
  });

  it("writes measured_mAh for consecutive samples in either order", () => {
    const a = mk(1, 80), b = mk(2, 79);
    expect(measuredCol([a, b])).toEqual(["", "10.0000"]);
    expect(measuredCol([b, a])).toEqual(["10.0000", ""]);
  });

  it("leaves measured_mAh empty for charging, sq gaps, session changes and missing soc", () => {
    const a = mk(1, 80);
    expect(measuredCol([a, mk(2, 79, { chargeState: 1 })])[1]).toBe("");
    expect(measuredCol([mk(1, 80, { chargeState: 2 }), mk(2, 79)])[1]).toBe("");
    expect(measuredCol([a, mk(3, 79)])[1]).toBe("");
    expect(measuredCol([a, mk(2, 79, { session: "b" })])[1]).toBe("");
    expect(measuredCol([a, mk(2, 79, { socRaw: undefined })])[1]).toBe("");
    expect(measuredCol([a, { ...mk(2, 79), sq: undefined }])[1]).toBe("");
  });

  it("summarises only the windows the gauge covers", () => {
    expect(gaugeSummary([mk(1, 80, { chargeState: 1 })], model)).toBeNull();
    const g = gaugeSummary([mk(1, 80), mk(2, 79), mk(4, 70)], model);
    expect(g).toMatchObject({ windows: 1, seconds: 3600, periodS: 3 * 3600 });
    expect(g?.measuredMah).toBeCloseTo(10);
  });
});

import { describe, expect, it } from "vitest";

import { devicePatchBody } from "@/lib/devices";

const cur = { label: "Kid", defaultToAlias: "mom" };

describe("devicePatchBody", () => {
  it("sends nothing when unchanged", () => {
    expect(devicePatchBody(cur, { ...cur })).toEqual({});
  });
  it("sends only the label when only it changed", () => {
    expect(devicePatchBody(cur, { ...cur, label: "Kid 2" })).toEqual({ label: "Kid 2" });
  });
  it("sets or changes the default by alias", () => {
    expect(devicePatchBody({ ...cur, defaultToAlias: "" }, { ...cur, defaultToAlias: "dad" })).toEqual({
      defaultToAlias: "dad",
    });
    expect(devicePatchBody(cur, { ...cur, defaultToAlias: "dad" })).toEqual({ defaultToAlias: "dad" });
  });
  it("clears the default with null, not an empty string", () => {
    expect(devicePatchBody(cur, { ...cur, defaultToAlias: "" })).toEqual({ defaultToAlias: null });
  });
});

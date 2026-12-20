/** Device naming and label-edit helpers. The id is a machine-issued key
 *  (`pgr-` + 8 hex); the label is the human-facing, editable name. */

import { api } from "@/lib/api";
import { familyQuery } from "@/lib/family-context";
import type { FirmwareScope } from "@/lib/firmware";

/** Max label length in characters, client side. The relay counts UTF-8 bytes
 *  (1..32) and answers 422 otherwise; that message is shown as-is. */
export const DEVICE_LABEL_MAX_CHARS = 32;

/** The device's display name: its label, or the id when the label is empty. */
export function deviceName(d: { id?: string; label?: string | null }): string {
  return d.label?.trim() ? d.label : (d.id ?? "");
}

export interface DevicePatch {
  label?: string;
  /** Alias to set, `null` to clear; omitted leaves it unchanged. */
  defaultToAlias?: string | null;
}

/** `PATCH /api/{admin|family}/devices/{id}`; the Firestore listener refreshes the row.
 *  A new label shows on the pager after its next credential rotation. */
export function patchDevice(scope: FirmwareScope, deviceId: string, body: DevicePatch): Promise<unknown> {
  const p = `/${scope}/devices/${encodeURIComponent(deviceId)}`;
  return api.patch(scope === "family" ? p + familyQuery() : p, body);
}

/** Only the fields that differ from the device's current values. */
export function devicePatchBody(
  current: { label: string; defaultToAlias: string },
  next: { label: string; defaultToAlias: string }
): DevicePatch {
  const body: DevicePatch = {};
  if (next.label !== current.label) body.label = next.label;
  if (next.defaultToAlias !== current.defaultToAlias) body.defaultToAlias = next.defaultToAlias || null;
  return body;
}

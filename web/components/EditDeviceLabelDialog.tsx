"use client";

import { useState } from "react";
import Alert from "@mui/material/Alert";
import Button from "@mui/material/Button";
import Dialog from "@mui/material/Dialog";
import DialogActions from "@mui/material/DialogActions";
import DialogContent from "@mui/material/DialogContent";
import DialogTitle from "@mui/material/DialogTitle";
import IconButton from "@mui/material/IconButton";
import MenuItem from "@mui/material/MenuItem";
import Stack from "@mui/material/Stack";
import TextField from "@mui/material/TextField";
import EditIcon from "@mui/icons-material/Edit";

import { ApiError } from "@/lib/api";
import { DEVICE_LABEL_MAX_CHARS, deviceName, devicePatchBody, patchDevice } from "@/lib/devices";
import type { FirmwareScope } from "@/lib/firmware";
import { useFullScreenDialog } from "@/lib/useFullScreenDialog";

export interface RecipientOption {
  uid: string;
  alias: string;
}

interface EditableDevice {
  id: string;
  label: string;
  defaultToUid?: string | null;
}

/** Picker value for a current default that is not among `recipients`, so "none" still reads as a change. */
const UNLISTED_DEFAULT = "\u0000unlisted";

interface DialogProps {
  device: EditableDevice;
  scope: FirmwareScope;
  recipients?: RecipientOption[];
  onClose: () => void;
}

function LabelDialog({ device, scope, recipients, onClose }: DialogProps) {
  const fullScreen = useFullScreenDialog();
  const listedAlias = recipients?.find((r) => r.uid === device.defaultToUid)?.alias;
  const unlisted = !!device.defaultToUid && listedAlias === undefined;
  const initialAlias = listedAlias ?? (unlisted ? UNLISTED_DEFAULT : "");
  const [value, setValue] = useState(device.label);
  const [defaultAlias, setDefaultAlias] = useState(initialAlias);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const body = devicePatchBody(
    { label: device.label, defaultToAlias: initialAlias },
    { label: value.trim(), defaultToAlias: defaultAlias }
  );
  const changed = Object.keys(body).length > 0;

  async function save() {
    setBusy(true);
    setError(null);
    try {
      await patchDevice(scope, device.id, body);
      onClose();
    } catch (err) {
      setError(err instanceof ApiError ? String(err.detail ?? err.message) : "Failed to save device");
      setBusy(false);
    }
  }

  return (
    <Dialog fullScreen={fullScreen} open onClose={busy ? undefined : onClose} fullWidth maxWidth="xs">
      <DialogTitle>
        {recipients ? "Edit" : "Rename"} {deviceName(device)}
      </DialogTitle>
      <DialogContent>
        {error && (
          <Alert severity="error" sx={{ mb: 2 }}>
            {error}
          </Alert>
        )}
        <Stack spacing={2} sx={{ mt: 1 }}>
          <TextField
            autoFocus
            fullWidth
            label="Label"
            value={value}
            onChange={(e) => setValue(e.target.value)}
            slotProps={{ htmlInput: { maxLength: DEVICE_LABEL_MAX_CHARS } }}
            helperText="The pager shows the new name after its next credential rotation."
          />
          {recipients && (
            <TextField
              select
              label="Default recipient (optional)"
              value={defaultAlias}
              onChange={(e) => setDefaultAlias(e.target.value)}
              fullWidth
            >
              <MenuItem value="">(none -- broadcast to all allowed)</MenuItem>
              {unlisted && <MenuItem value={UNLISTED_DEFAULT}>(current: not in this list)</MenuItem>}
              {recipients.map((u) => (
                <MenuItem key={u.uid} value={u.alias}>
                  @{u.alias}
                </MenuItem>
              ))}
            </TextField>
          )}
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose} disabled={busy}>
          Cancel
        </Button>
        <Button onClick={() => void save()} disabled={busy || !value.trim() || !changed}>
          Save
        </Button>
      </DialogActions>
    </Dialog>
  );
}

/** Pencil button that opens the edit dialog for one device. The default-recipient
 *  picker appears only when `recipients` is given. */
export default function EditDeviceLabelButton({
  device,
  scope,
  recipients,
}: {
  device: EditableDevice;
  scope: FirmwareScope;
  recipients?: RecipientOption[];
}) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <IconButton size="small" aria-label={`rename ${deviceName(device)}`} onClick={() => setOpen(true)}>
        <EditIcon fontSize="inherit" />
      </IconButton>
      {open && <LabelDialog device={device} scope={scope} recipients={recipients} onClose={() => setOpen(false)} />}
    </>
  );
}

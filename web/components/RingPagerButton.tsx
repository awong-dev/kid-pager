"use client";

/** "Ring pager" / "Stop": asks the owner's pager to play its locate tune until a key is pressed
 * (`POST /api/conversations/{alias}/ring`), with the newest order's status beside it. Shown
 * under the same conditions as `LocateNowButton`. */

import { useEffect, useMemo, useState } from "react";
import Button from "@mui/material/Button";
import Dialog from "@mui/material/Dialog";
import DialogActions from "@mui/material/DialogActions";
import DialogContent from "@mui/material/DialogContent";
import DialogContentText from "@mui/material/DialogContentText";
import DialogTitle from "@mui/material/DialogTitle";
import Snackbar from "@mui/material/Snackbar";
import Stack from "@mui/material/Stack";
import Typography from "@mui/material/Typography";
import NotificationsActiveIcon from "@mui/icons-material/NotificationsActive";

import { ApiError } from "@/lib/api";
import { useAuth } from "@/lib/auth-context";
import { useLive } from "@/lib/live";
import { threadMessagesQuery } from "@/lib/live/queries";
import { RING_MAX_S, latestRingStatus, ringPager } from "@/lib/ring";
import type { MessageDoc } from "@/lib/types";

// Ring orders sit in the same query as the thread; this many newest messages is enough to find one.
const RECENT_MESSAGES = 30;

export const OFFLINE_NOTE = "Pager offline; it rings only if it reconnects within 5 minutes.";
export const CANNOT_RING_NOTE =
  "This pager can't ring: its firmware is too old or it has no buzzer. Update the firmware from Devices.";

export function ringErrorText(err: unknown): string {
  if (err instanceof ApiError) {
    const detail = String(err.detail ?? "");
    if (err.status === 409 && detail.includes("cannot ring")) return CANNOT_RING_NOTE;
    return detail || "Ring request failed.";
  }
  return "Ring request failed.";
}

export default function RingPagerButton({
  alias,
  ownerUid,
}: {
  alias: string | undefined;
  ownerUid: string | undefined;
}) {
  const { me } = useAuth();
  const [busy, setBusy] = useState(false);
  const [confirm, setConfirm] = useState(false);
  const [snack, setSnack] = useState<string | null>(null);
  const [now, setNow] = useState(() => Date.now());

  const convKey = me && ownerUid ? [me.uid, ownerUid].sort().join("_") : null;
  const { docs } = useLive<MessageDoc>(
    convKey && me ? threadMessagesQuery(convKey, me.uid, RECENT_MESSAGES) : null
  );
  const status = useMemo(
    () => latestRingStatus(docs.map((d) => ({ id: d.id, ...d.data })), now),
    [docs, now]
  );

  const timed = status?.state === "waiting" || status?.state === "ringing";
  useEffect(() => {
    if (!timed) return;
    const t = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(t);
  }, [timed]);

  const ringing = status?.state === "ringing" && !status.isStop;

  async function send(s: number) {
    if (!alias) return;
    setBusy(true);
    try {
      const resp = await ringPager(alias, s);
      setNow(Date.now());
      setSnack(s > 0 && !resp.online ? OFFLINE_NOTE : s > 0 ? "Ring requested." : "Stop requested.");
    } catch (err) {
      setSnack(ringErrorText(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <Stack direction="row" spacing={1} sx={{ alignItems: "center" }}>
        <Button
          size="small"
          variant="outlined"
          startIcon={<NotificationsActiveIcon />}
          disabled={busy || !alias}
          onClick={() => (ringing ? void send(0) : setConfirm(true))}
        >
          {ringing ? "Stop" : "Ring pager"}
        </Button>
        {status && (
          <Typography variant="caption" color="text.secondary">
            {status.isStop ? "ring " : ""}
            {status.text}
          </Typography>
        )}
      </Stack>
      <Dialog open={confirm} onClose={() => setConfirm(false)}>
        <DialogTitle>Ring this pager?</DialogTitle>
        <DialogContent>
          <DialogContentText>
            The pager plays a loud tune for up to {RING_MAX_S / 60} minutes, until someone presses a key.
          </DialogContentText>
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setConfirm(false)}>Cancel</Button>
          <Button
            variant="contained"
            onClick={() => {
              setConfirm(false);
              void send(RING_MAX_S);
            }}
          >
            Ring pager
          </Button>
        </DialogActions>
      </Dialog>
      <Snackbar open={snack !== null} autoHideDuration={6000} onClose={() => setSnack(null)} message={snack} />
    </>
  );
}

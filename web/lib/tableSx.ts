import type { SxProps, Theme } from "@mui/material/styles";

/** `sx` for a `TableContainer`: horizontal scroll; the given 1-based columns hide below `md`. */
export function responsiveTableSx(hideOnXs: number[] = [], stickyFirst = false): SxProps<Theme> {
  const hidden: Record<string, unknown> = {};
  for (const n of hideOnXs) {
    hidden[`& tr > :nth-child(${n})`] = { display: { xs: "none", md: "table-cell" } };
  }
  if (stickyFirst) {
    hidden["& tr > :first-child"] = { position: "sticky", left: 0, zIndex: 1, bgcolor: "background.paper" };
  }
  return { overflowX: "auto", maxWidth: "100%", ...hidden } as SxProps<Theme>;
}

/** `sx` for a `TableContainer` that never scrolls sideways: cell text, chips and buttons wrap
 * instead, and the given 1-based columns hide below `md`. */
export function fitTableSx(hideOnXs: number[] = []): SxProps<Theme> {
  const hidden: Record<string, unknown> = {};
  for (const n of hideOnXs) {
    hidden[`& tr > :nth-child(${n})`] = { display: { xs: "none", md: "table-cell" } };
  }
  return {
    overflowX: "visible",
    maxWidth: "100%",
    "& table": { width: "100%" },
    "& th, & td": { px: { xs: 0.75, sm: 1.5 } },
    "& td": { overflowWrap: "anywhere" },
    "& .MuiChip-root": { height: "auto", maxWidth: "100%" },
    "& .MuiChip-label": { whiteSpace: "normal", py: "2px" },
    "& .MuiButton-root": { whiteSpace: "normal", textAlign: "left", minWidth: 0 },
    ...hidden,
  } as SxProps<Theme>;
}

# Hardware

| Path | What |
|---|---|
| `carrier/` | Carrier board (current: v2) and, under `carrier/panel/`, the panel board for the e-ink glass. |
| `carrier-minimal/` | v1-minimal: a carrier fork powered and flashed through the Walter's own USB. |
| `enclosure/` | Printed faceplates (carrier v1, v2 and minimal) for the [survivalgear.us aluminium tin](https://www.survivalgear.us/products/aluminum-altoid-tins). Too large for a genuine Altoids tin. |
| `PERIPHERALS-BOM.md` | Shopping list for everything that is not on the boards. |

## Revisions

Each revision is a git tag and a GitHub release. The release carries the KiCad
sources and the JLCPCB production files (gerber zip, BOM, placement) exactly
as they were sent for fabrication.

| Revision | Tag | What | In this tree |
|---|---|---|---|
| Carrier v1 | [`hw-v1`](https://github.com/awong-dev/kid-pager/releases/tag/hw-v1) | First fabricated carrier and panel boards, before cost reduction. | history only |
| Carrier v2 | [`hw-v2`](https://github.com/awong-dev/kid-pager/releases/tag/hw-v2) | Cost-reduced carrier and panel boards. See `carrier/COST-REDUCTION-NOTES.md`. | `carrier/` |
| Carrier v1-minimal | [`hw-v1-minimal`](https://github.com/awong-dev/kid-pager/releases/tag/hw-v1-minimal) | Minimal carrier fork. | `carrier-minimal/` |

Hardware tags are `hw-*`. Software releases are `vX.Y.Z` and are separate;
the firmware version string ignores hardware tags.

## Cutting a hardware release

1. In KiCad, open the board and run the Fabrication Toolkit plugin. It writes
   `production/` (gerber zip, `bom.csv`, `positions.csv`) beside the project.
2. Commit the KiCad files and `production/` together.
3. Tag and push: `git tag -a hw-v3 -m "Carrier v3" && git push origin hw-v3`.
4. Write release notes to a file and run
   `tools/hw_release.sh hw-v3 "Hardware: carrier v3" notes.md hardware/carrier`.
   Add this revision to the table above.

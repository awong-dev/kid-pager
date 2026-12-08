# Peripherals shopping list

Everything a pager needs that is **not** soldered onto the carrier and panel
boards by JLCPCB. Quantities are for one pager. Take the manufacturer part
number to Digi-Key or Mouser and search for it; the distributor numbers are
there to save a search.

Part numbers were looked up in December 2026. Prices are single-unit and
approximate; stock changes, so check the live page.

## 1. Core parts (every build)

| Qty | What | Manufacturer part | Digi-Key | Mouser | ~Price | Notes |
|---|---|---|---|---|---|---|
| 1 | Walter module (ESP32-S3 + LTE-M + GNSS) | DPTechnics P000000100 | stub page only | 392-P000000100 | $85 | See "Where to buy the Walter" below. |
| 1 | Keyboard, M5Stack CardKB v1.1 | M5Stack U035-B | 2221-U035-B-ND | 170-U035-B | $8 | Must be the **-B** (v1.1). Plain U035 is obsolete. |
| 1 | SIM, Soracom global plan01s, 3-in-1 | Soracom 4573326590372 | 4412-4573326590372-ND | search the part number | $9 | Punch out the nano size. Fit it in the Walter **before** soldering the Walter to the carrier. |
| 1 | Battery, LiPo 3.7 V 2500 mAh | Adafruit 328 | 1528-1840-ND | 485-328 | $15 | Comes with a JST PH plug, which does not fit the carrier; see the cable rows. |
| 1 | Piezo disc, 20 mm, with leads (optional) | Same Sky (CUI) CEB-20D64 | 102-1126-ND | search the part number | $2 | |
| 1 | Haptic disc, 8 mm LRA, with leads (optional) | Vybronics VG0825001U | 1670-VG0825001U-ND | search the part number | $4 | |

### Where to buy the Walter

| Seller | Link | Notes |
|---|---|---|
| Mouser | [392-P000000100](https://www.mouser.com/ProductDetail/392-P000000100) | |
| Crowd Supply | [crowdsupply.com/dptechnics/walter](https://www.crowdsupply.com/dptechnics/walter) | Where the Walter launched. |
| Soracom store | [soracom.io/store/walter](https://soracom.io/store/walter) | |
| QuickSpot (the maker) | [quickspot.io](https://www.quickspot.io) | |
| Digi-Key | [P000000100](https://www.digikey.com/en/products/detail/dptechnics/P000000100/28244041) | Stub page; check whether it can actually be ordered. |

The Walter is also sold as a devkit (DPTechnics P000000101, Mouser
392-P000000101) that bundles antennas, a Soracom SIM and cables. Check what
is in the box before buying those separately.

## 2. Jumper cables

All carrier and panel connectors are JST SH (1.0 mm pitch).

| Qty | What | Manufacturer part | Digi-Key | ~Price | Used for |
|---|---|---|---|---|---|
| 1 | 8-pin SH to SH, 2" | JST A08SR08SR30K51A | 455-3000-ND | $2 | Carrier to panel board (display). Plugs in, no soldering. |
| 1 | 2-pin SH to SH, 2" | JST A02SR02SR30K51A | 455-2997-ND | $1 | Carrier to panel board (front light). Plugs in, no soldering. |
| 2 | 2-pin SH to SH, 6" | JST A02SR02SR30K152A | 455-3001-ND | $1.16 | Cut each in half to get 4 pigtails: battery, piezo, haptic, one spare. |
| 1 | 4-pin SH to SH, 100 mm (Qwiic / STEMMA QT) | Adafruit 4210 | 1528-4210-ND | $1 | Cut in half; splice one half to the CardKB. The other half is a spare. |

Watch the suffix on the JST parts. The ones above end in **A**; the
otherwise identical parts ending in **B** have the wire order flipped at one
end.

Splices: 2 wires for the battery, 4 for the CardKB, 2 each for the piezo and
the haptic disc. Check battery polarity against the carrier silkscreen with a
meter before plugging it in. A reversed pigtail is the easy mistake here.

## 3. Antennas: pick ONE fork based on whether the enclosure is metal

The Walter has two U.FL jacks, one for LTE and one for GNSS. You need two
antennas to get both functions.

The LTE antenna is required. **Never power the Walter without an LTE
antenna attached.** It can damage the modem.

The GNSS antenna is optional. Cell-based location will still work without
GNSS and in a large city is almost as good. However, if you get one, the
**GNSS antenna must be passive.** The Walter does not power its GNSS jack, so
an "active" antenna (anything listing an LNA) will never get a fix.

### Plastic case fork (cheaper flex antennas on the inside)

Use stick-on antennas that plug straight into the Walter. Cheapest and smallest.
It will not work inside a metal case such as the Altoids tin.

| Qty | What | Manufacturer part | Digi-Key | ~Price | Notes |
|---|---|---|---|---|---|
| 1 | LTE flex antenna, U.FL, 698-4000 MHz | Molex 2091420180 | WM26399-ND | $3.40 | 180 mm cable. Does not cover band 71 (617-698 MHz). |
| 1 | GNSS flex antenna, U.FL, passive (optional) | Taoglas FXP611.07.0092C | 931-1236-ND | $8-12 | The antenna the Walter datasheet names. 38 x 37 mm, 92 mm cable. |

### Metal case fork (external antenna on an SMA jack outside the Faraday cage)

The metal case requires a different antenna that exits the Faraday cage and
can handle having a very large ground plane right next to the antenna. For
the LTE antenna this is done with a tilt/swivel antenna that can move out of
the ground plane. For the GNSS antenna, we use something that can
capacitively couple to the metal itself. In both cases, the tin needs to be
grounded as it becomes an extension of the antenna.

| Qty | What | Manufacturer part | Digi-Key | ~Price | Notes |
|---|---|---|---|---|---|
| 1 | U.FL to SMA bulkhead jack pigtail, 3" | Pulse W9003M | 553-W9003M-ND | $5 | Must be W9003**M**. Plain W9003 is RP-SMA and will not fit the antenna. |
| 1 | LTE whip antenna, SMA male, tilt/swivel | TE Linx ANT-LTE-MON-SMA-L | 343-ANT-LTE-MON-SMA-L-ND | $14 | 617 MHz-3.8 GHz, for LTE-M. |
| 1 | Ceramic patch antenna (optional) | Taoglas GP.1575.25.2.A.02 | 931-1016-ND | $4.65 | For GNSS. Listed as RF ANT 1.575GHZ CER PATCH PIN. |
| 1 | U.FL coax cable for the ceramic patch (optional) | TE Connectivity 2148999-4 | 17-2148999-4-ND | $1.25 | Any U.FL cable works. Get a cheap one. |

## 4. Not from Digi-Key or Mouser

| Qty | What | Where |
|---|---|---|
| 1 | Carrier board + panel board, assembled | JLCPCB, from the files in `hardware/carrier/` |
| 1 | E-ink display, one of the three below | see below |
| 1 | Enclosure | Get creative :) |

### Display options

The panel board is designed for a Good Display 2.9" black-and-white panel
with front light. However, these must be ordered from China and have high
shipping costs and delays.

The Orient Display panels are in North America (with a distribution house in
Seattle) and are pin-compatible with the Good Display ones. However, their
2.9" offering does not have a front light. Only the 2.13" one does. Using
the 2.13" will work, but you will need to update the firmware for the smaller
dimensions.

Do NOT get a 4-color e-ink screen. Aside from using a different protocol for
the pixels, the refresh times for color e-ink are so slow as to be unusable
for typing.

| Display | Part | Where | Notes |
|---|---|---|---|
| Good Display 2.9" with front light | GDEY029T94-FL03 | Good Display (about $14) | The perfect size for an Altoids tin, and it has a front light. |
| Orient Display 2.9" | AES128296A00-2.9ENRS | Orient Display | This is a drop-in replacement but does NOT have a front light. |
| Orient Display 2.13" with front light | AEZ122250A00-2.13ENRWS | Orient Display | This will need a firmware change for the different resolution. |

Cheaper LCSC equivalents for the piezo, haptic disc and pigtails, which can
ship in the same parcel as the JLCPCB order, are listed in
`hardware/carrier/COST-REDUCTION-NOTES.md`.

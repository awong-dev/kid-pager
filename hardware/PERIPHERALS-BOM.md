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
| 1 | 8-pin SH to SH, 2" | JST A08SR08SR30K51B | 455-3012-ND | $2 | Carrier to panel board (display). Plugs in, no soldering. |
| 1 | 2-pin SH to SH, 2" | JST A02SR02SR30K51B | 455-3009-ND | $1 | Carrier to panel board (front light). Plugs in, no soldering. |
| 2 | 2-pin SH to SH, 6" | JST A02SR02SR30K152B | 455-3013-ND | $1.20 | Cut each in half to get 4 pigtails: battery, piezo, haptic, one spare. |
| 1 | 4-pin SH to SH, 100 mm (Qwiic / STEMMA QT) | Adafruit 4210 | 1528-4210-ND | $1 | Cut in half; splice one half to the CardKB. The other half is a spare. |

Watch the suffix on the JST parts. The ones above end in **B**; the
otherwise identical parts ending in **A** have the wire order flipped at one
end.

Splices: 2 wires for the battery, 4 for the CardKB, 2 each for the piezo and
the haptic disc. Check battery polarity against the carrier silkscreen with a
meter before plugging it in. A reversed pigtail is the easy mistake here.

## 3. Antennas: pick ONE fork

The Walter has two U.FL jacks, one for LTE and one for GNSS.

- **Never power the Walter without an LTE antenna attached.** It can damage
  the modem.
- **GNSS antennas must be passive.** The Walter does not power its GNSS jack,
  so an "active" antenna (anything listing an LNA) will never get a fix.
- GNSS is optional. Without it the pager still reports cell-tower location.

### Fork A: plastic case, flex antennas inside

Stick-on antennas that plug straight into the Walter. Cheapest and smallest.
Does not work inside a metal case such as the Altoids tin.

| Qty | What | Manufacturer part | Digi-Key | ~Price | Notes |
|---|---|---|---|---|---|
| 1 | LTE flex antenna, U.FL, 698-4000 MHz | Molex 2091420180 | WM26399-ND | $3.40 | 180 mm cable. Does not cover band 71 (617-698 MHz). |
| 1 | GNSS flex antenna, U.FL, passive (optional) | Taoglas FXP611.07.0092C | 931-1236-ND | $8-12 | The antenna the Walter datasheet names. 38 x 37 mm, 92 mm cable. |

### Fork B: hard or metal case, external antenna on an SMA jack

A short pigtail brings the Walter's U.FL jack out to an SMA jack mounted in a
hole in the case wall, and a whip antenna screws onto it. This is what the
Altoids tin prototype uses.

| Qty | What | Manufacturer part | Digi-Key | ~Price | Notes |
|---|---|---|---|---|---|
| 1 | U.FL to SMA bulkhead jack pigtail, 3" | Pulse W9003M | 553-W9003M-ND | $5 | Must be W9003**M**. Plain W9003 is RP-SMA and will not fit the antenna. |
| 1 | LTE whip antenna, SMA male, tilt/swivel | TE Linx ANT-LTE-MON-SMA-L | 343-ANT-LTE-MON-SMA-L-ND | $14 | 617 MHz-3.8 GHz. |

GNSS in this fork (optional, **not yet tried on a prototype**):

- Plastic hard case: use the Taoglas flex antenna from Fork A inside the case.
- Metal case: a second W9003M pigtail plus a passive SMA GNSS antenna such as
  the Taoglas TS.07.0113. Its Digi-Key listing was not confirmed. Most SMA
  GNSS antennas are active, so read the listing for "passive" before buying.

## 4. Not from Digi-Key or Mouser

| Qty | What | Where |
|---|---|---|
| 1 | Carrier board + panel board, assembled | JLCPCB, from the files in `hardware/carrier/` |
| 1 | E-ink display with front light, one of the two below | see below |
| 1 | Enclosure, tape or hot glue, M2 screws | your choice |

### Display options

The panel board takes either glass; the display connector and its circuit are
the same for both.

| Display | Part | Where | Notes |
|---|---|---|---|
| Good Display 2.9" with front light | GDEY029T94-FL03 | Good Display (about $14) | **This is the one the pager uses** and the only one tested. Front light plugs into the fitted connector (FL-A). |
| Orient Display 2.13" with front light | AEZ122250A00-2.13ENRWS | Orient Display | Alternative the panel board was laid out to accept; not tested. Its front-light tail needs the second, unpopulated connector (FL-B) soldered on. See `hardware/carrier/README.md` note 8b. |

Cheaper LCSC equivalents for the piezo, haptic disc and pigtails, which can
ship in the same parcel as the JLCPCB order, are listed in
`hardware/carrier/COST-REDUCTION-NOTES.md`.

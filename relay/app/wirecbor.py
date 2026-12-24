"""CBOR wire envelope (docs/PROTOCOL.md §10): integer-keyed maps on the wire, text keys in JSON.
Only keys are renamed, one level down for nested shapes; `KEYMAP` is the flat namespace."""

from __future__ import annotations

import base64
from typing import Any

import cbor2

# docs/PROTOCOL.md §10: one flat integer namespace; new fields take the next free integer.
# 52 (`xport`) is retired; do not reuse.
KEYMAP: dict[str, int] = {
    "v": 0,
    "id": 1,
    "ts": 2,
    "from": 3,
    "body": 4,
    "ack": 5,
    "kind": 6,
    "to": 7,
    "loc": 8,
    "req": 9,
    "cached": 10,
    "err": 11,
    "n": 12,
    "sig": 13,
    "bv": 14,
    "name": 15,
    "ph": 16,
    "d": 17,
    "c": 18,
    "p": 19,
    "more": 20,
    "state": 21,
    "mode": 22,
    "batt_mv": 23,
    "rssi": 24,
    "session": 25,
    "fw": 26,
    "loc_period_s": 27,
    "loc_min_s": 28,
    "ok": 29,
    "pw": 30,
    "k": 31,
    "host": 32,
    "port": 33,
    "ca": 34,
    "flags": 35,
    "label": 36,
    "apn": 37,
    "cfg": 38,
    "tls": 39,
    "ca_url": 40,
    "ca_sha": 41,
    "ca_fp": 42,
    "loc_backoff_s": 43,
    # `/up kind:"sms_log"` fields; `body`/`id`/`ts`/`kind`/`n`/`sig` reuse keys above.
    "peer": 44,
    "dir": 45,
    "st": 46,
    "sms_ts": 47,
    "sms_lost": 48,
    # `/loc` optional `cell` sub-map (docs/PROTOCOL.md §13.2).
    "cell": 49,
    # `/status` MQTT-session generation counter within a boot.
    "link": 50,
    # `/down msg` group-author alias, absent on one-to-one pages.
    "sndr": 51,
    # 52 (`xport`) is retired; do not reuse.
    # Crash diagnostics (optional): `rst` = esp_reset_reason_t of the last reset, `stage` =
    # main-loop stage index, `abn` = abnormal resets since power-on.
    "rst": 53,
    "stage": 54,
    "abn": 55,
    # docs/PROTOCOL.md §3.8: `/up grp_req`'s requested member aliases.
    "m": 56,
    # docs/PROTOCOL.md §3.7: the `/down book` nudge's fetch endpoint.
    "url": 57,
    # docs/PROTOCOL.md §3.7/§5.1: `/status`'s book-pull capability gate.
    "bpull": 58,
    # Crash diagnostics (optional): the AT command name the main loop was stuck on.
    "stallcmd": 59,
    # `why` = reason an unsolicited `/loc` was sent (tstr, still|cell|move|gnss|stop), `loc_move_s`
    # = GNSS-while-moving interval (int, 0 = off); docs/PROTOCOL.md §13.2.
    "why": 60,
    "loc_move_s": 61,
    # `/status` OTA fields: img = running image id (short), ota = capability gate,
    # ota_t/ota_st/ota_pct/ota_err = job target/state/percent/error.
    "img": 62,
    "ota": 63,
    "ota_t": 64,
    "ota_st": 65,
    "ota_pct": 66,
    "ota_err": 67,
    # `/status` battery-stats sub-map.
    "bs": 68,
    # `/status` GNSS-enabled flag (uint 0/1).
    "gnss": 69,
    # `/status` carrier name (tstr <= 24).
    "car": 70,
    # PROTOCOL.md §5.1: `/status`'s modem temperature, tenths of a degree C.
    "temp_dc": 71,
    # `/status` font-partition state (uint 0 = no assets_ota row, 1 = factory fonts, 2 = assets_ota
    # active) and the active assets_ota id (16 lowercase hex, only when ast == 2).
    "ast": 72,
    "ast_id": 73,
    # `rcpt` (PROTOCOL.md §3.2): the up page's wire id (tstr <= 16) and the failure reason
    # (tstr <= 16, only with `st:"failed"`); `st` reuses key 46.
    "ref": 74,
    "rsn": 75,
    # `/status` max body bytes (uint, 1024 on long-message firmware). Never 52.
    "mb": 76,
    # `/status` move capability (uint 1) and the move report map (CBOR only, docs/MOVE_DESIGN.md
    # §12.2).
    "mvc": 77,
    "mv": 78,
    "brc": 79,
    "br": 80,
    # `book`: the owner's bridge SMS number, absent when none.
    "num": 81,
    # `/down cmd` (docs/PROTOCOL.md §3.2) and `/status` command capability bitmask (CBOR only).
    "cmd": 82,
    "cmdc": 83,
}
REVERSE_KEYMAP: dict[int, str] = {v: k for k, v in KEYMAP.items()}

# Sub-map keys, PROTOCOL.md §10 "Sub-map keys".
LOC_KEYMAP: dict[str, int] = {"lat": 0, "lon": 1, "acc": 2, "fix_ts": 3, "src": 4}
# `/status` `bs` sub-map; arrays pass through.
BS_KEYMAP: dict[str, int] = {
    "sq": 0, "dt": 1, "sl": 2, "aw": 3, "ns": 4, "x1": 5,
    "rl": 6, "rf": 7, "mvn": 8, "cn": 9, "md": 10, "re": 11,
    "sa": 12, "sr": 13, "sp": 14,
    "soc": 15, "cr": 16, "chg": 17, "pg": 18, "rs": 19,
}  # fmt: skip
_REVERSE_BS: dict[int, str] = {v: k for k, v in BS_KEYMAP.items()}
CONTACT_KEYMAP: dict[str, int] = {"a": 0, "n": 1, "t": 2}
REQUEST_KEYMAP: dict[str, int] = {"n": 0, "s": 1}
LOCK_KEYMAP: dict[str, int] = {"clear": 0, "auto": 1}
# `cfg.ca = {url, sha}`.
CA_KEYMAP: dict[str, int] = {"url": 0, "sha": 1}
# `cfg.sms = [{n, p}, ...]`, one entry per SMS contact; its own namespace, unrelated to
# `CONTACT_KEYMAP` though both use `n`.
SMS_CONTACT_KEYMAP: dict[str, int] = {"n": 0, "p": 1}
# PROTOCOL.md §10's `cfg` sub-map: `lock=0`, `ca=1`, `sms=2`; 3 (`wifi`) is retired, do not reuse.
CFG_KEYMAP: dict[str, int] = {
    "lock": 0, "ca": 1, "sms": 2, "ota": 4, "loc": 5,
    # `cfg.ast`, the font-image job.
    "ast": 6,
    # `cfg.mv`, the move order, cancel or proof.
    "mv": 7,
    # `cfg.br`, the bearer-change try or proof.
    "br": 8,
}  # fmt: skip
# `cfg.br` (docs/PROTOCOL.md §3.2) and the `/status` `br` report (§5.1).
BR_KEYMAP: dict[str, int] = {"id": 0, "b": 1, "ok": 2}
BR_REPORT_KEYMAP: dict[str, int] = {"id": 0, "st": 1, "rsn": 2}
# `cfg.mv` (docs/MOVE_DESIGN.md §12.1); `ca` reuses `CA_KEYMAP`.
MV_KEYMAP: dict[str, int] = {"id": 0, "host": 1, "port": 2, "ca": 3, "cancel": 4, "ok": 5}
# `/status` `mv` report (§12.2).
MV_REPORT_KEYMAP: dict[str, int] = {"id": 0, "st": 1, "rsn": 2, "at": 3}
# `cfg.ota`: `img`/`osha`/`base` are 64-hex digests in JSON and 32-byte bstr in CBOR; `fmt` is
# "full"/"delta" in JSON and 0/1 in CBOR.
OTA_KEYMAP: dict[str, int] = {
    "img": 0,
    "isz": 1,
    "url": 2,
    "osz": 3,
    "osha": 4,
    "fmt": 5,
    "base": 6,
    "psz": 7,
    "cancel": 8,
    # Asset-format version: required in `cfg.ast`, ignored by the firmware in `cfg.ota`.
    "fv": 9,
}
_OTA_HASH_KEYS = ("img", "osha", "base")
_OTA_FMT_TO_INT: dict[str, int] = {"full": 0, "delta": 1}
_OTA_FMT_FROM_INT: dict[int, str] = {v: k for k, v in _OTA_FMT_TO_INT.items()}
# docs/PROTOCOL.md §13.2: `cell = {mcc, mnc, tac, ci, rsrp}`.
CELL_KEYMAP: dict[str, int] = {"mcc": 0, "mnc": 1, "tac": 2, "ci": 3, "rsrp": 4}

_REVERSE_LOC = {v: k for k, v in LOC_KEYMAP.items()}
_REVERSE_CONTACT = {v: k for k, v in CONTACT_KEYMAP.items()}
_REVERSE_REQUEST = {v: k for k, v in REQUEST_KEYMAP.items()}
_REVERSE_LOCK = {v: k for k, v in LOCK_KEYMAP.items()}
_REVERSE_CA = {v: k for k, v in CA_KEYMAP.items()}
_REVERSE_SMS_CONTACT = {v: k for k, v in SMS_CONTACT_KEYMAP.items()}
_REVERSE_CFG = {v: k for k, v in CFG_KEYMAP.items()}
_REVERSE_MV = {v: k for k, v in MV_KEYMAP.items()}
_REVERSE_MV_REPORT = {v: k for k, v in MV_REPORT_KEYMAP.items()}
_REVERSE_BR = {v: k for k, v in BR_KEYMAP.items()}
_REVERSE_BR_REPORT = {v: k for k, v in BR_REPORT_KEYMAP.items()}
_REVERSE_CELL = {v: k for k, v in CELL_KEYMAP.items()}
_REVERSE_OTA = {v: k for k, v in OTA_KEYMAP.items()}
# `cfg.loc = {gnss}`, `gnss` is a bool.
CFG_LOC_KEYMAP: dict[str, int] = {"gnss": 0}
_REVERSE_CFG_LOC = {v: k for k, v in CFG_LOC_KEYMAP.items()}
# `/down cmd` (docs/PROTOCOL.md §3.2): one member per command; `cmd.ring = {s}`.
CMD_KEYMAP: dict[str, int] = {"ring": 0}
RING_KEYMAP: dict[str, int] = {"s": 0}
_REVERSE_CMD = {v: k for k, v in CMD_KEYMAP.items()}
_REVERSE_RING = {v: k for k, v in RING_KEYMAP.items()}


def _ota_to_int(v: dict[str, Any]) -> dict[int, Any]:
    out: dict[int, Any] = {}
    for k, val in v.items():
        if k in _OTA_HASH_KEYS and isinstance(val, str):
            val = bytes.fromhex(val)
        elif k == "fmt" and isinstance(val, str):
            val = _OTA_FMT_TO_INT[val]
        out[OTA_KEYMAP[k]] = val
    return out


def _ota_to_names(v: dict[Any, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, val in v.items():
        name = _REVERSE_OTA.get(k)
        if name is None:
            continue
        if name in _OTA_HASH_KEYS and isinstance(val, bytes):
            val = val.hex()
        elif name == "fmt" and isinstance(val, int):
            val = _OTA_FMT_FROM_INT.get(val, val)
        out[name] = val
    return out


def _mv_to_int(v: dict[str, Any]) -> dict[int, Any]:
    out: dict[int, Any] = {}
    for k, val in v.items():
        if k == "ca" and isinstance(val, dict):
            val = {CA_KEYMAP[ck]: cv for ck, cv in val.items()}
        out[MV_KEYMAP[k]] = val
    return out


def _mv_to_names(v: dict[Any, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, val in v.items():
        name = _REVERSE_MV.get(k)
        if name is None:
            continue
        if name == "ca" and isinstance(val, dict):
            val = {_REVERSE_CA[ck]: cv for ck, cv in val.items() if ck in _REVERSE_CA}
        out[name] = val
    return out


def _value_to_int_keys(name: str, value: Any) -> Any:
    if name == "mv" and isinstance(value, dict):
        return {MV_REPORT_KEYMAP[k]: v for k, v in value.items() if k in MV_REPORT_KEYMAP}
    if name == "br" and isinstance(value, dict):
        return {BR_REPORT_KEYMAP[k]: v for k, v in value.items() if k in BR_REPORT_KEYMAP}
    if name == "bs" and isinstance(value, dict):
        return {BS_KEYMAP[k]: v for k, v in value.items() if k in BS_KEYMAP}
    if name == "loc" and isinstance(value, dict):
        return {LOC_KEYMAP[k]: v for k, v in value.items()}
    if name == "cell" and isinstance(value, dict):
        return {CELL_KEYMAP[k]: v for k, v in value.items()}
    if name == "c" and isinstance(value, list):
        return [{CONTACT_KEYMAP[k]: v for k, v in item.items()} for item in value]
    if name == "p" and isinstance(value, list):
        return [{REQUEST_KEYMAP[k]: v for k, v in item.items()} for item in value]
    if name == "cmd" and isinstance(value, dict):
        return {
            CMD_KEYMAP[k]: {RING_KEYMAP[rk]: rv for rk, rv in v.items()} if k == "ring" else v
            for k, v in value.items()
            if k in CMD_KEYMAP
        }
    if name == "cfg" and isinstance(value, dict):
        out: dict[int, Any] = {}
        for k, v in value.items():
            if k == "lock" and isinstance(v, dict):
                out[CFG_KEYMAP["lock"]] = {LOCK_KEYMAP[lk]: lv for lk, lv in v.items()}
            elif k == "ca" and isinstance(v, dict):
                # `cfg.ca = {url, sha}`; `sha` is absent on an un-pin push (`url=""`, §4.4).
                out[CFG_KEYMAP["ca"]] = {CA_KEYMAP[ck]: cv for ck, cv in v.items()}
            elif k == "sms" and isinstance(v, list):
                # `cfg.sms = [{n, p}, ...]`: the whole list, republished each time; empty means no
                # contacts.
                out[CFG_KEYMAP["sms"]] = [
                    {SMS_CONTACT_KEYMAP[sk]: sv for sk, sv in item.items()} for item in v
                ]
            elif k == "ota" and isinstance(v, dict):
                out[CFG_KEYMAP["ota"]] = _ota_to_int(v)
            elif k == "ast" and isinstance(v, dict):
                out[CFG_KEYMAP["ast"]] = _ota_to_int(v)
            elif k == "mv" and isinstance(v, dict):
                out[CFG_KEYMAP["mv"]] = _mv_to_int(v)
            elif k == "br" and isinstance(v, dict):
                out[CFG_KEYMAP["br"]] = {BR_KEYMAP[bk]: bv for bk, bv in v.items()}
            elif k == "loc" and isinstance(v, dict):
                out[CFG_KEYMAP["loc"]] = {CFG_LOC_KEYMAP[lk]: lv for lk, lv in v.items()}
            else:
                # §3.2: unknown members of cfg are ignored: a future member passes through under
                # its JSON name.
                out[k] = v
        return out
    return value


def _value_to_names(name: str, value: Any) -> Any:
    if name == "mv" and isinstance(value, dict):
        return {_REVERSE_MV_REPORT[k]: v for k, v in value.items() if k in _REVERSE_MV_REPORT}
    if name == "br" and isinstance(value, dict):
        return {_REVERSE_BR_REPORT[k]: v for k, v in value.items() if k in _REVERSE_BR_REPORT}
    if name == "bs" and isinstance(value, dict):
        return {_REVERSE_BS[k]: v for k, v in value.items() if k in _REVERSE_BS}
    if name == "loc" and isinstance(value, dict):
        return {_REVERSE_LOC[k]: v for k, v in value.items()}
    if name == "cell" and isinstance(value, dict):
        # §13.2: unknown sub-keys are ignored: dropped, not raised, like unknown top-level keys.
        return {_REVERSE_CELL[k]: v for k, v in value.items() if k in _REVERSE_CELL}
    if name == "c" and isinstance(value, list):
        return [{_REVERSE_CONTACT[k]: v for k, v in item.items()} for item in value]
    if name == "p" and isinstance(value, list):
        return [{_REVERSE_REQUEST[k]: v for k, v in item.items()} for item in value]
    if name == "cmd" and isinstance(value, dict):
        # Unknown members and sub-keys are ignored (§3.2).
        return {
            _REVERSE_CMD[k]: (
                {_REVERSE_RING[rk]: rv for rk, rv in v.items() if rk in _REVERSE_RING}
                if k == CMD_KEYMAP["ring"] and isinstance(v, dict)
                else v
            )
            for k, v in value.items()
            if k in _REVERSE_CMD
        }
    if name == "cfg" and isinstance(value, dict):
        out: dict[str, Any] = {}
        for k, v in value.items():
            if k == CFG_KEYMAP["lock"] and isinstance(v, dict):
                out["lock"] = {_REVERSE_LOCK[lk]: lv for lk, lv in v.items()}
            elif k == CFG_KEYMAP["ca"] and isinstance(v, dict):
                out["ca"] = {_REVERSE_CA[ck]: cv for ck, cv in v.items()}
            elif k == CFG_KEYMAP["sms"] and isinstance(v, list):
                out["sms"] = [
                    {_REVERSE_SMS_CONTACT[sk]: sv for sk, sv in item.items()} for item in v
                ]
            elif k == CFG_KEYMAP["ota"] and isinstance(v, dict):
                out["ota"] = _ota_to_names(v)
            elif k == CFG_KEYMAP["ast"] and isinstance(v, dict):
                out["ast"] = _ota_to_names(v)
            elif k == CFG_KEYMAP["mv"] and isinstance(v, dict):
                out["mv"] = _mv_to_names(v)
            elif k == CFG_KEYMAP["br"] and isinstance(v, dict):
                out["br"] = {_REVERSE_BR[bk]: bv for bk, bv in v.items() if bk in _REVERSE_BR}
            elif k == CFG_KEYMAP["loc"] and isinstance(v, dict):
                # Unknown sub-keys are ignored.
                out["loc"] = {_REVERSE_CFG_LOC[lk]: lv for lk, lv in v.items() if lk in _REVERSE_CFG_LOC}
            else:
                out[_REVERSE_CFG.get(k, k)] = v
        return out
    return value


def translate_to_int(obj: dict[str, Any]) -> dict[int, Any]:
    """`obj` (JSON names) -> a dict keyed by `KEYMAP` integers, nested sub-maps one level down."""
    return {KEYMAP[name]: _value_to_int_keys(name, value) for name, value in obj.items()}


def translate_to_names(raw: dict[int, Any]) -> dict[str, Any]:
    """Inverse of `translate_to_int`; unknown integer keys are dropped, not raised (§3.1)."""
    result: dict[str, Any] = {}
    for k, v in raw.items():
        name = REVERSE_KEYMAP.get(k)
        if name is None:
            continue
        result[name] = _value_to_names(name, v)
    return result


def to_json_safe(obj: Any) -> Any:
    """Replaces every `bytes` value with unpadded base64url text, as JSON cannot carry bytes."""
    if isinstance(obj, bytes):
        return base64.urlsafe_b64encode(obj).rstrip(b"=").decode("ascii")
    if isinstance(obj, dict):
        return {k: to_json_safe(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [to_json_safe(v) for v in obj]
    return obj


def map_header(count: int) -> bytes:
    """CBOR definite-length map header (RFC 8949 §3.1, major type 5) for `count` pairs."""
    if count < 24:
        return bytes([0xA0 | count])
    if count < 256:
        return bytes([0xB8, count])
    if count < 65536:
        return bytes([0xB9]) + count.to_bytes(2, "big")
    return bytes([0xBA]) + count.to_bytes(4, "big")


def parse_map_header(b: bytes) -> tuple[int, int]:
    """Reads a definite-length map header: `(count, header_len)`; `ValueError` for anything else."""
    if not b or not is_cbor(b):
        raise ValueError("not a CBOR definite-length map")
    first = b[0]
    info = first & 0x1F
    if info < 24:
        return info, 1
    if info == 24:
        return b[1], 2
    if info == 25:
        return int.from_bytes(b[1:3], "big"), 3
    if info == 26:
        return int.from_bytes(b[1:5], "big"), 5
    raise ValueError("unsupported CBOR map header (indefinite or reserved)")


def is_cbor(b: bytes) -> bool:
    """§3's first-byte dispatch: `0x7B` (JSON `{`) vs `0xA0-0xBF` (a definite-length CBOR map)."""
    return bool(b) and 0xA0 <= b[0] <= 0xBF


def encode(obj: dict[str, Any]) -> bytes:
    """`obj` (JSON names) -> a definite-length CBOR map with integer keys; values are unchanged."""
    return cbor2.dumps(translate_to_int(obj))


def decode(b: bytes) -> dict[str, Any]:
    """Inverse of `encode`: CBOR bytes -> a dict with JSON names."""
    raw = cbor2.loads(b)
    if not isinstance(raw, dict):
        raise TypeError("top-level CBOR value is not a map")
    return translate_to_names(raw)

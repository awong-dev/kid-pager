"""US Mobile: `BALANCE` and `TOPUP` to 888-878-1488. A top-up is a conversation: `TOPUP` answers
with numbered menus, and `parse` picks the option for the pack being bought."""

from __future__ import annotations

import re

from app.carriers.base import (
    Balance,
    Command,
    Event,
    LowWarning,
    Pack,
    SimInfo,
    TopupFailed,
    TopupOk,
    TopupPrompt,
    Unknown,
)

SERVICE_NUMBER = "+18888781488"

_NUM = r"(\d{1,3}(?:,\d{3})+|\d+)"
_UNIT = r"(?:text(?:s| messages?)?|sms(?:es)?|messages?)"
_COUNT_THEN_REMAINING = re.compile(
    _NUM + r"\s*" + _UNIT + r"\b[^.\n]{0,40}?\b(?:remaining|remain|left|available)\b", re.IGNORECASE
)
_REMAINING_THEN_COUNT = re.compile(
    r"\b(?:remaining|left|available|balance)\b[^0-9\n]{0,40}" + _NUM + r"\s*" + _UNIT + r"\b", re.IGNORECASE
)
# "You have -4 TEXTS, 0 MINUTES and 100MB DATA": an overdrawn line reports a negative count.
_HAVE_COUNT = re.compile(r"\bhave\s+(-?(?:\d{1,3}(?:,\d{3})+|\d+))\s*" + _UNIT + r"\b", re.IGNORECASE)
_UNLIMITED = re.compile(r"\bunlimited\b[^.\n]{0,20}\b" + _UNIT, re.IGNORECASE)
_OUT = re.compile(
    r"\b(?:no (?:more )?" + _UNIT + r"|out of " + _UNIT + r"|" + _UNIT
    + r" (?:are |have been |has been )?(?:used up|exhausted|depleted))\b",
    re.IGNORECASE,
)
_TOPUP = re.compile(r"top[\s-]?up", re.IGNORECASE)
_OK = re.compile(
    r"\b(?:success\w*|added|purchased|confirmed|completed?|activated|applied)\b", re.IGNORECASE
)
_FAIL = re.compile(
    r"\b(?:fail\w*|unable|declin\w*|insufficient|could not|couldn'?t|error|unsuccessful|invalid"
    r"|not\s+success\w*|not (?:available|eligible|allowed|enabled)|didn.?t (?:quite )?get that)\b",
    re.IGNORECASE,
)
_ADDED = re.compile(
    _NUM + r"\s*(?:more\s+)?" + _UNIT + r"\s+(?:have been |has been |were |was )?(?:added|purchased)"
    r"|(?:added|purchased)\s+" + _NUM + r"\s*" + _UNIT,
    re.IGNORECASE,
)
_LOW = re.compile(
    r"\b(?:running low|low on|almost (?:out|used|gone)|nearly (?:out|used))\b", re.IGNORECASE
)

# "Which one would you like to Top Up? \n 1) DATA\n 2) TALK\n 3) TEXT"
_OPTION = re.compile(r"^\s*(\d{1,2})\s*[).:-]\s*(.+?)\s*$", re.MULTILINE)
_TEXT_OPTION = re.compile(r"\b(?:texts?|sms)\b", re.IGNORECASE)
_PACK_OPTION = re.compile(r"(?<![\d,.$])100(?![\d,.])")
_CONFIRM = re.compile(
    r"\b(?:reply|text|send)\s+[\"'“]?(YES|Y|CONFIRM)[\"'”]?\s+to\s+(?:confirm|purchase|buy|proceed|complete)",
    re.IGNORECASE,
)


def _menu_reply(text: str) -> str | None:
    """The option number to send back: the 100-text pack on a size menu, else the TEXT row."""
    options = _OPTION.findall(text)
    if len(options) < 2:
        return None
    sized = [n for n, label in options if _PACK_OPTION.search(label)]
    if len(sized) == 1:
        return sized[0]
    texts = [n for n, label in options if _TEXT_OPTION.search(label)]
    return texts[0] if len(texts) == 1 else None


def _int(raw: str) -> int:
    return int(raw.replace(",", ""))


def _first_group(m: re.Match[str]) -> int:
    return _int(next(g for g in m.groups() if g))


class UsMobile:
    id = "usmobile"
    name = "US Mobile"
    service_numbers = frozenset({SERVICE_NUMBER})

    def matches(self, sim: SimInfo) -> bool:
        """SIM name only: an MVNO SIM reports its host network's MCC/MNC."""
        name = (sim.simName or "").lower().replace(" ", "")
        return "usmobile" in name

    def balance_command(self) -> Command | None:
        return Command(method="sms", to=SERVICE_NUMBER, text="BALANCE")

    def topup_packs(self) -> list[Pack]:
        return [
            Pack(
                id="text100",
                label="100 texts",
                texts=100,
                command=Command(method="sms", to=SERVICE_NUMBER, text="TOPUP"),
            )
        ]

    def parse(self, sender: str, text: str) -> Event:
        reply = _menu_reply(text)
        if reply is None and (m := _CONFIRM.search(text)):
            reply = m.group(1).upper()
        if reply is not None:
            return TopupPrompt(reply=reply)
        if _TOPUP.search(text):
            if _FAIL.search(text):
                return TopupFailed(reason=" ".join(text.split())[:120])
            if _OK.search(text):
                added = _ADDED.search(text)
                left = _COUNT_THEN_REMAINING.search(text) or _REMAINING_THEN_COUNT.search(text)
                return TopupOk(
                    added=_first_group(added) if added else None,
                    balance=_first_group(left) if left else None,
                )
        if _UNLIMITED.search(text):
            return Balance(texts=None)
        m = (
            _HAVE_COUNT.search(text)
            or _COUNT_THEN_REMAINING.search(text)
            or _REMAINING_THEN_COUNT.search(text)
        )
        if m:
            return Balance(texts=_first_group(m))
        if _OUT.search(text):
            return Balance(texts=0)
        if _LOW.search(text):
            return LowWarning(texts=None)
        return Unknown()

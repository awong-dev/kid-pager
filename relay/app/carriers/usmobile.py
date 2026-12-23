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
_DATA = re.compile(r"(\d+(?:\.\d+)?)\s*(MB|GB)\s+DATA", re.IGNORECASE)
_OK = re.compile(
    r"\b(?:success\w*|added|purchased|confirmed|completed?|activated|applied)\b", re.IGNORECASE
)
_FAIL = re.compile(
    r"\b(?:fail\w*|unable|declin\w*|insufficient|could not|couldn'?t|error|unsuccessful|invalid"
    r"|not\s+success\w*|not (?:available|eligible|allowed|enabled)|didn.?t (?:quite )?get that)\b",
    re.IGNORECASE,
)
# "Successfully purchased.\nYou can view your invoice at ...": the last message of a top-up.
_PURCHASED = re.compile(r"\bsuccessfully purchased\b", re.IGNORECASE)
_ADDED = re.compile(
    _NUM + r"\s*(?:more\s+)?" + _UNIT + r"\s+(?:have been |has been |were |was )?(?:added|purchased)"
    r"|(?:added|purchased)\s+" + _NUM + r"\s*" + _UNIT,
    re.IGNORECASE,
)
_LOW = re.compile(
    r"\b(?:running low|low on|almost (?:out|used|gone)|nearly (?:out|used))\b", re.IGNORECASE
)

# The top-up conversation, as recorded 2026-12-23:
#   TOPUP -> "Which one would you like to Top Up? \n 1) DATA\n 2) TALK\n 3) TEXT"
#   3     -> "Select how much TEXT you would like to add: \n 1) 1,000 Texts - $4.0 ... 5) 100 Texts - $2.0 ..."
#   5     -> '100 Texts will be added. Reply "Y" to confirm, or type a different option ...'
#   Y     -> "Successfully purchased. ..."
# Options are chosen by label, never by position, and anything that is not exactly the pack at
# no more than its ceiling price stops the conversation before the confirming reply.
PACK_TEXTS = 100
PACK_MAX_PRICE = 2.50
_OPTION = re.compile(r"^\s*(\d{1,2})\s*[).:-]\s*(.+?)\s*$", re.MULTILINE)
_KIND_OPTION = re.compile(r"^(?:texts?|sms)$", re.IGNORECASE)
_SIZE_OPTION = re.compile(
    r"^(\d{1,3}(?:,\d{3})+|\d+|unlimited)\s+texts?\b[^$\n]*(?:\$\s*(\d+(?:\.\d+)?))?", re.IGNORECASE
)
_CONFIRM = re.compile(
    r"^\s*(\d{1,3}(?:,\d{3})+|\d+)\s+texts?\s+will be added\b.*?"
    r"\breply\s+[\"'“]?(Y|YES)[\"'”]?\s+to\s+confirm\b",
    re.IGNORECASE | re.DOTALL,
)


def _stop(why: str) -> TopupFailed:
    return TopupFailed(reason=f"stopped before buying: {why}")


def _conversation(text: str) -> Event | None:
    """The answer to a top-up question, a refusal to go on, or None when `text` is not one."""
    m = _CONFIRM.search(text)
    if m:
        if _int(m.group(1)) != PACK_TEXTS:
            return _stop(f"the carrier would add {m.group(1)} texts, not {PACK_TEXTS}")
        return TopupPrompt(step="confirm", reply=m.group(2).upper())
    options = _OPTION.findall(text)
    if len(options) < 2:
        return None
    sizes = [(n, _SIZE_OPTION.match(label)) for n, label in options]
    if any(sm for _, sm in sizes):
        wanted = [
            (n, sm) for n, sm in sizes
            if sm and sm.group(1).lower() != "unlimited" and _int(sm.group(1)) == PACK_TEXTS
        ]
        if len(wanted) != 1:
            return _stop(f"no single {PACK_TEXTS}-text option on the carrier's menu")
        n, sm = wanted[0]
        if sm.group(2) is None:
            return _stop(f"no price shown for {PACK_TEXTS} texts")
        if float(sm.group(2)) > PACK_MAX_PRICE:
            return _stop(f"{PACK_TEXTS} texts now cost ${sm.group(2)} (ceiling ${PACK_MAX_PRICE:.2f})")
        return TopupPrompt(step="size", reply=n)
    kinds = [n for n, label in options if _KIND_OPTION.match(label)]
    if len(kinds) == 1:
        return TopupPrompt(step="kind", reply=kinds[0])
    return None


def _int(raw: str) -> int:
    return int(raw.replace(",", ""))


def _data_mb(text: str) -> int | None:
    m = _DATA.search(text)
    if m is None:
        return None
    value = float(m.group(1)) * (1024 if m.group(2).upper() == "GB" else 1)
    return round(value)


def _first_group(m: re.Match[str]) -> int:
    return _int(next(g for g in m.groups() if g))


class UsMobile:
    id = "usmobile"
    name = "US Mobile"
    service_numbers = frozenset({SERVICE_NUMBER})
    # Flips once one complete `TOPUP` conversation is recorded in the tests: it ends in a success
    # reply that parses `TopupOk`, and a following BALANCE shows what was added.
    auto_topup_ok = False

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

    def parse(self, sender: str, text: str, *, expecting_topup: bool = False) -> Event:
        """A menu or confirm prompt is a `TopupPrompt` (answered only while a top-up waits).
        Other top-up wording is a result only while one awaits its reply: the carrier's own
        "out of texts, text TOPUP" message is balance evidence otherwise."""
        asked = _conversation(text)
        if isinstance(asked, TopupPrompt):
            return asked
        if asked is not None:
            return asked if expecting_topup else Unknown()
        if expecting_topup and _PURCHASED.search(text):
            return TopupOk()
        if expecting_topup and _TOPUP.search(text):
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
            return Balance(texts=_first_group(m), dataMb=_data_mb(text))
        if _OUT.search(text):
            return Balance(texts=0)
        if _LOW.search(text):
            return LowWarning(texts=None)
        return Unknown()

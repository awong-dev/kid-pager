"""US Mobile's reply parser (`app/carriers/usmobile.py`)."""

from __future__ import annotations

import pytest

from app.carriers import registry
from app.carriers.base import (
    Balance,
    LowWarning,
    SimInfo,
    TopupFailed,
    TopupOk,
    TopupPrompt,
    Unknown,
)
from app.carriers.usmobile import SERVICE_NUMBER, UsMobile

C = UsMobile()
SENDER = SERVICE_NUMBER

# These fixtures are shapes the tolerant parser accepts, not recorded replies.
PROVISIONAL_BALANCE = [
    ("You have 45 texts remaining.", 45),
    ("You have 12 text messages left this cycle.", 12),
    ("Remaining: 1,250 SMS", 1250),
    ("Texts left: 7 texts", 7),
    ("You have 0 texts remaining.", 0),
    ("You have no texts remaining on your plan.", 0),
    ("Top up anytime: reply 'Top-up text 100'. You have 30 texts left.", 30),
]
# Recorded from the carrier, 2026-12-22.
RECORDED_BALANCE = [
    ("You have 0 TEXTS, 0 MINUTES and 100MB DATA", 0),
    ("You have -4 TEXTS, 0 MINUTES and 100MB DATA", -4),
]
RECORDED_REJECTED = (
    'Sorry, we didn\'t quite get that. Reply "BALANCE" to check remaining balance or "TOPUP" to add '
    "Data, Talk & Text."
)
RECORDED_MENU = "Which one would you like to Top Up? \n 1) DATA\n 2) TALK\n 3) TEXT"
RECORDED_SIZE_MENU = (
    "Select how much TEXT you would like to add: \n 1) 1,000 Texts - $4.0\n 2) Unlimited Text - $6.0"
    "\n 3) 300 Texts - $3.0\n 4) 50 Texts - $1.5\n 5) 100 Texts - $2.0\n 6) 2,000 Texts - $5.0"
)
RECORDED_CONFIRM = (
    '100 Texts will be added. Reply "Y" to confirm, or type a different option to make changes. '
    'To start over, reply "TOPUP".'
)
RECORDED_PURCHASED = (
    "Successfully purchased.\nYou can view your invoice at https://app.usmobile.com/dashboard/app/orders"
)
PROVISIONAL_UNLIMITED = ["Your plan includes unlimited texts."]
PROVISIONAL_TOPUP_OK = [
    ("Top-up successful! 100 texts have been added. You now have 145 texts remaining.", 100, 145),
    ("Your top-up is confirmed. 100 texts added.", 100, None),
    ("Top-up complete.", None, None),
]
PROVISIONAL_TOPUP_FAILED = [
    "Top-up failed: payment was declined.",
    "We were unable to complete your top-up.",
    "Your top-up was not successful.",
]
PROVISIONAL_LOW = ["Heads up: you're running low on texts."]
PROVISIONAL_UNKNOWN = [
    "Thanks for texting US Mobile. Visit usmobile.com for help.",
    "Reply STOP to unsubscribe.",
    "",
]


@pytest.mark.parametrize(("text", "texts"), PROVISIONAL_BALANCE)
def test_provisional_balance_shapes(text: str, texts: int):
    assert C.parse(SENDER, text) == Balance(texts=texts)


@pytest.mark.parametrize(("text", "texts"), RECORDED_BALANCE)
def test_recorded_balance_replies(text: str, texts: int):
    assert C.parse(SENDER, text) == Balance(texts=texts, dataMb=100)
    assert C.parse(SENDER, text, expecting_topup=True) == Balance(texts=texts, dataMb=100)


def test_data_is_parsed_in_mb_or_gb():
    assert C.parse(SENDER, "You have 5 TEXTS, 0 MINUTES and 2GB DATA") == Balance(texts=5, dataMb=2048)
    assert C.parse(SENDER, "You have 5 TEXTS, 0 MINUTES and 1.5 GB DATA") == Balance(texts=5, dataMb=1536)
    assert C.parse(SENDER, "You have 45 texts remaining.") == Balance(texts=45, dataMb=None)


def test_recorded_rejection_is_a_failed_topup_only_while_one_waits():
    assert isinstance(C.parse(SENDER, RECORDED_REJECTED, expecting_topup=True), TopupFailed)
    assert C.parse(SENDER, RECORDED_REJECTED) == Unknown()


def test_recorded_menu_picks_text_whether_or_not_a_top_up_waits():
    assert C.parse(SENDER, RECORDED_MENU) == TopupPrompt(step="kind", reply="3")
    assert C.parse(SENDER, RECORDED_MENU, expecting_topup=True) == TopupPrompt(step="kind", reply="3")


def test_out_of_texts_reply_mentioning_topup_is_balance_evidence_when_nothing_waits():
    text = "You are out of texts. Reply TOPUP to top up."
    assert C.parse(SENDER, text) == Balance(texts=0)


@pytest.mark.parametrize(("text", "added", "balance"), PROVISIONAL_TOPUP_OK)
def test_provisional_topup_ok(text: str, added: int | None, balance: int | None):
    assert C.parse(SENDER, text, expecting_topup=True) == TopupOk(added=added, balance=balance)
    assert not isinstance(C.parse(SENDER, text), TopupOk)


@pytest.mark.parametrize("text", PROVISIONAL_TOPUP_FAILED)
def test_provisional_topup_failed(text: str):
    ev = C.parse(SENDER, text, expecting_topup=True)
    assert isinstance(ev, TopupFailed) and ev.reason


@pytest.mark.parametrize(
    ("text", "expected"),
    [(t, Balance(texts=None)) for t in PROVISIONAL_UNLIMITED]
    + [(t, LowWarning(texts=None)) for t in PROVISIONAL_LOW],
)
def test_provisional_unlimited_and_low_shapes(text: str, expected: Balance | LowWarning):
    assert C.parse(SENDER, text) == expected


@pytest.mark.parametrize("text", PROVISIONAL_UNKNOWN)
def test_provisional_unknown_is_never_a_guess(text: str):
    assert C.parse(SENDER, text) == Unknown()


def test_automatic_top_up_stays_off_until_a_real_exchange_is_recorded():
    # Flip only with a recorded success reply that ends a full TOPUP conversation that parses `TopupOk` above.
    assert C.auto_topup_ok is False and registry.GENERIC.auto_topup_ok is False


def test_service_number_and_commands():
    assert C.service_numbers == frozenset({"+18888781488"})
    cmd = C.balance_command()
    assert cmd is not None and (cmd.method, cmd.to, cmd.text) == ("sms", "+18888781488", "BALANCE")
    (pack,) = C.topup_packs()
    assert pack.id == "text100" and pack.texts == 100
    assert pack.command.text == "TOPUP" and pack.command.to == "+18888781488"


def test_matches_on_the_sim_name_only():
    assert C.matches(SimInfo(simName="US Mobile"))
    assert C.matches(SimInfo(simName="usmobile"))
    # An MVNO SIM reports its host network: MCC/MNC and network name prove nothing.
    assert not C.matches(SimInfo(simOperator="310260", netName="US Mobile"))
    assert not C.matches(SimInfo(simOperator="310260", simName="T-Mobile"))
    assert not C.matches(SimInfo())


def test_registry_matches_and_falls_back_to_generic():
    assert registry.match(SimInfo(simName="US Mobile")).id == "usmobile"
    assert registry.match(SimInfo(simName="Verizon")).id == "generic"
    assert registry.match(None).id == "generic"
    assert registry.get("nope").id == "generic" and registry.get(None).id == "generic"
    generic = registry.GENERIC
    assert generic.balance_command() is None and generic.topup_packs() == []
    assert generic.service_numbers == frozenset()
    assert [c.id for c in registry.all_carriers()] == ["usmobile", "generic"]


def test_recorded_conversation_after_the_first_menu():
    assert C.parse(SENDER, RECORDED_SIZE_MENU, expecting_topup=True) == TopupPrompt(step="size", reply="5")
    assert C.parse(SENDER, RECORDED_CONFIRM, expecting_topup=True) == TopupPrompt(step="confirm", reply="Y")
    assert C.parse(SENDER, RECORDED_PURCHASED, expecting_topup=True) == TopupOk()
    assert C.parse(SENDER, RECORDED_PURCHASED) == Unknown()


def test_options_are_chosen_by_label_when_the_carrier_reorders_them():
    kinds = "Which one would you like to Top Up? \n 1) TEXT\n 2) DATA\n 3) TALK"
    assert C.parse(SENDER, kinds) == TopupPrompt(step="kind", reply="1")
    sizes = "Select how much TEXT you would like to add: \n 1) 100 Texts - $2.0\n 2) 1,000 Texts - $4.0"
    assert C.parse(SENDER, sizes) == TopupPrompt(step="size", reply="1")


STOPPED = [
    # dearer than the ceiling
    "Select how much TEXT you would like to add: \n 1) 50 Texts - $1.5\n 2) 100 Texts - $4.0",
    # no price
    "Select how much TEXT you would like to add: \n 1) 50 Texts\n 2) 100 Texts",
    # the pack is gone
    "Select how much TEXT you would like to add: \n 1) 50 Texts - $1.5\n 2) 1,000 Texts - $4.0",
    # two rows claim it
    "Select how much TEXT you would like to add: \n 1) 100 Texts - $2.0\n 2) 100 Texts - $1.0",
    # the confirm names another amount
    '1,000 Texts will be added. Reply "Y" to confirm, or type a different option to make changes.',
]


@pytest.mark.parametrize("text", STOPPED)
def test_anything_but_the_pack_at_its_price_stops_the_conversation(text: str):
    event = C.parse(SENDER, text, expecting_topup=True)
    assert isinstance(event, TopupFailed) and event.reason.startswith("stopped before buying")
    assert C.parse(SENDER, text) == Unknown()


@pytest.mark.parametrize(
    "text",
    [
        "Which one would you like to Top Up? \n 1) DATA\n 2) TALK",
        "Pick a plan:\n 1) Light\n 2) Unlimited Premium",
        'Reply "Y" to confirm your order.',
    ],
)
def test_an_unrecognised_question_is_not_answered(text: str):
    assert C.parse(SENDER, text, expecting_topup=True) == Unknown()

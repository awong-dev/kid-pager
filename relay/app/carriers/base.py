"""Carrier types."""

from __future__ import annotations

from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field


class SimInfo(BaseModel):
    """What the phone's TelephonyManager reports in its heartbeat (`status.carrier`)."""

    model_config = ConfigDict(extra="ignore")

    simOperator: str | None = Field(default=None, max_length=16)
    simName: str | None = Field(default=None, max_length=80)
    netName: str | None = Field(default=None, max_length=80)


class BalanceDoc(BaseModel):
    """`texts` is the allowance as of `at` (None: an unlimited plan, never warns)."""

    model_config = ConfigDict(extra="ignore")

    texts: int | None = None
    at: int = 0
    source: Literal["carrier", "manual", "estimate"] = "carrier"
    # Data left in MB when the carrier reports it (a renewal may restore data but not texts).
    dataMb: int | None = None


class RenewalDoc(BaseModel):
    """The plan's inferred renewal: local day of month (family zone) and when it was seen."""

    model_config = ConfigDict(extra="ignore")

    day: int = Field(ge=1, le=31)
    at: int


class AutoState(BaseModel):
    """Automatic top-up bookkeeping. `heldReason` is failed, paused_unconfirmed, paused_failed
    or limit."""

    model_config = ConfigDict(extra="ignore")

    pausedAt: int | None = None
    pausedRow: str | None = None
    # Rows at or before this are ignored by the pause and backoff rules (set by a resume).
    resumedAt: int = 0
    heldReason: str | None = None
    heldAt: int | None = None
    retryAt: int | None = None


class CarrierState(BaseModel):
    """`bridges/{id}.carrier`. All times are epoch seconds."""

    model_config = ConfigDict(extra="ignore")

    id: str = "generic"
    # True when an admin chose `id` (a heartbeat then never changes it).
    manual: bool = False
    balance: BalanceDoc | None = None
    # SMS parts sent since `balance` was taken (acks' `parts`, else the relay's own count).
    sentSince: int = 0
    lastCheckAt: int | None = None
    unknownReplies: int = 0
    # Check bookkeeping.
    partsSinceCheck: int = 0
    checkDue: bool = False
    awaiting: bool = False
    misses: int = 0
    # Low / out notice track; `level` is ok, low or out.
    level: str = "ok"
    levelSince: int = 0
    levelNotifiedAt: int | None = None
    # The earliest time the daily check may be queued; `None` falls back to `CHECK_EVERY_S`.
    nextCheckAt: int | None = None
    renewal: RenewalDoc | None = None
    auto: AutoState = AutoState()


class Command(BaseModel):
    """Something to send the carrier; only `method="sms"` is built, `"ussd"` is rejected."""

    model_config = ConfigDict(frozen=True)

    method: Literal["sms", "ussd"] = "sms"
    to: str
    text: str


class Pack(BaseModel):
    """One purchasable top-up; `texts` is how many it adds (`None`: the carrier decides)."""

    model_config = ConfigDict(frozen=True)

    id: str
    label: str
    texts: int | None
    command: Command


class Balance(BaseModel):
    """The carrier's own statement of the allowance. `texts=None`: unlimited."""

    kind: Literal["balance"] = "balance"
    texts: int | None = None
    dataMb: int | None = None


class TopupOk(BaseModel):
    """A top-up went through; `added` and `balance` are set when the reply states them."""

    kind: Literal["topup_ok"] = "topup_ok"
    added: int | None = None
    balance: int | None = None


class TopupFailed(BaseModel):
    kind: Literal["topup_failed"] = "topup_failed"
    reason: str = ""


class LowWarning(BaseModel):
    """ "You are running low". `texts` when the text says how many are left."""

    kind: Literal["low"] = "low"
    texts: int | None = None


class TopupPrompt(BaseModel):
    """The carrier asked a question in the middle of a top-up; `reply` is the answer to send.
    `step` names the question, so each is answered once and in order."""

    kind: Literal["topup_prompt"] = "topup_prompt"
    step: Literal["kind", "size", "confirm"]
    reply: str


class Unknown(BaseModel):
    kind: Literal["unknown"] = "unknown"


Event = Balance | TopupOk | TopupFailed | TopupPrompt | LowWarning | Unknown


class Carrier(Protocol):
    id: str
    name: str
    # Normalized (E.164) senders that are the carrier itself, never a person.
    service_numbers: frozenset[str]
    # True only once a real top-up exchange is a recorded fixture: one step, a success reply
    # that parses `TopupOk`, and a following balance showing what was added.
    auto_topup_ok: bool

    def matches(self, sim: SimInfo) -> bool: ...

    def balance_command(self) -> Command | None: ...

    def topup_packs(self) -> list[Pack]: ...

    def parse(self, sender: str, text: str, *, expecting_topup: bool = False) -> Event: ...

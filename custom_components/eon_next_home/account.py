"""The account's balance and payments: what E.ON holds, and what it takes.

Read-only figures from E.ON's account: the balance, where E.ON expects it to
be in a year, the direct debit, and E.ON's own review of whether that direct
debit is enough.
"""

from __future__ import annotations

import logging
from datetime import timedelta
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import DOMAIN
from .coordinator import RATE_LIMIT_ERROR, EonNextEVCoordinator, RidesOutBlips

_LOGGER = logging.getLogger(__name__)

# The balance moves once a day at most (a bill, a payment), so a few times a
# day is plenty
ACCOUNT_SCAN_INTERVAL = 6 * 60  # minutes
# Until the first good read: setup sends several queries at once, so a rate
# limit or network blip then shouldn't leave the figures unknown for 6 hours
ACCOUNT_RETRY_INTERVAL = 5  # minutes

# The direct debit: an account can also have card, BACS, payment slip or
# custom schedules, and schedules for a debt repayment plan or a final payment
DIRECT_DEBIT = "DIRECT_DEBIT"
GENERAL_ACCOUNT_PAYMENT = "GENERAL_ACCOUNT_PAYMENT"

# includeAllLedgers: E.ON's schema advises it, as otherwise only the main
# ledger counts towards the balance
QUERY_ACCOUNT_BALANCE = """
query GetAccountBalance($accountNumber: String!) {
  account(accountNumber: $accountNumber) {
    balanceDetails(includeAllLedgers: true) { amountAsMinorUnits }
    projectedBalance
    shouldReviewPayments
    canRenewTariff
    paymentAdequacy {
      suggestedDirectDebitAmount
      targetBalance
      reviewedAt
    }
    paymentSchedules(active: true, first: 10) {
      edges {
        node {
          scheduleType
          reason
          paymentAmount
          paymentFrequency
          paymentFrequencyMultiplier
          paymentDay
          isVariablePaymentAmount
          isPaymentHoliday
        }
      }
    }
  }
}
"""


def _pounds(pence: Any) -> float | None:
    """An amount in pence as pounds, or None if it can't be read."""
    if isinstance(pence, bool):
        return None
    try:
        return round(float(pence) / 100, 2)
    except (TypeError, ValueError):
        return None


def _flag(value: Any) -> bool | None:
    return value if isinstance(value, bool) else None


def _direct_debit(edges: list[dict[str, Any] | None]) -> dict[str, Any]:
    """The active direct debit schedule; empty if there isn't one.

    One for ordinary account payments (GENERAL_ACCOUNT_PAYMENT, E.ON's default)
    is preferred over one for, say, a debt repayment plan.
    """
    debits = [
        node
        for node in ((edge or {}).get("node") for edge in edges)
        if node and node.get("scheduleType") == DIRECT_DEBIT
    ]
    general = [d for d in debits if d.get("reason") == GENERAL_ACCOUNT_PAYMENT]
    return (general or debits or [{}])[0]


def parse_account(data: dict[str, Any]) -> dict[str, Any]:
    """The balance and payment figures, in pounds; None for any E.ON didn't give."""
    account = data.get("account") or {}
    adequacy = account.get("paymentAdequacy") or {}
    schedule = _direct_debit((account.get("paymentSchedules") or {}).get("edges") or [])
    frequency = schedule.get("paymentFrequency")
    variable = _flag(schedule.get("isVariablePaymentAmount"))
    # A variable direct debit takes each bill as it comes: E.ON gives its amount
    # as 0, which isn't what will be taken
    payment = None if variable else _pounds(schedule.get("paymentAmount"))
    return {
        "balance": _pounds(
            (account.get("balanceDetails") or {}).get("amountAsMinorUnits")
        ),
        "projected_balance": _pounds(account.get("projectedBalance")),
        "should_review_payments": _flag(account.get("shouldReviewPayments")),
        "can_renew_tariff": _flag(account.get("canRenewTariff")),
        "suggested_payment": _pounds(adequacy.get("suggestedDirectDebitAmount")),
        "target_balance": _pounds(adequacy.get("targetBalance")),
        "reviewed_at": adequacy.get("reviewedAt"),
        "payment": payment,
        "payment_frequency": frequency.lower() if isinstance(frequency, str) else None,
        "payment_every": schedule.get("paymentFrequencyMultiplier"),
        "payment_day": schedule.get("paymentDay"),
        "variable_payment": variable,
        "payment_holiday": _flag(schedule.get("isPaymentHoliday")),
    }


class EonNextAccountCoordinator(RidesOutBlips, DataUpdateCoordinator[dict[str, Any]]):
    """Fetches the account's balance and payment figures."""

    def __init__(self, hass: HomeAssistant, ev: EonNextEVCoordinator) -> None:
        """Initialise the coordinator."""
        super().__init__(
            hass,
            _LOGGER,
            name=f"{DOMAIN}_account",
            update_interval=timedelta(minutes=ACCOUNT_SCAN_INTERVAL),
        )
        self._ev = ev
        self.account_number = ev.account_number

    async def _async_update_data(self) -> dict[str, Any]:
        try:
            data = await self._ev.async_graphql_query(
                QUERY_ACCOUNT_BALANCE, {"accountNumber": self.account_number}
            )
        except UpdateFailed as err:
            if self._good_at is None:
                # Nothing read yet: try again soon rather than in 6 hours
                self.update_interval = timedelta(minutes=ACCOUNT_RETRY_INTERVAL)
            # A rate limit is E.ON being busy, not the account changing: keep
            # the figures shown and look again next time
            return self._ride_out(
                err, (RATE_LIMIT_ERROR,), timedelta(minutes=ACCOUNT_SCAN_INTERVAL)
            )
        self.update_interval = timedelta(minutes=ACCOUNT_SCAN_INTERVAL)
        self._note_good_poll()
        return parse_account(data)

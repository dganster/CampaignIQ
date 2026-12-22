"""Compare Treasury settlements, principal, and coupons with posted broker cash."""

import csv
import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from io import StringIO

from campaigniq.treasury_ladder import (
    CENT,
    ZERO,
    CashReceipt,
    TreasuryLot,
    TreasurySale,
)

CASH_COLUMNS = (
    "account",
    "cusip",
    "transaction_id",
    "due_date",
    "posted_date",
    "kind",
    "amount",
)


@dataclass(frozen=True)
class PostedCash:
    account: str
    cusip: str
    transaction_id: str
    due_date: date
    posted_date: date
    kind: str
    amount: Decimal


@dataclass(frozen=True)
class CashCheck:
    due_date: date
    account: str
    cusip: str
    kind: str
    expected: Decimal
    posted: Decimal
    status: str


def read_posted_cash(text: str) -> tuple[PostedCash, ...]:
    reader = csv.DictReader(StringIO(text.removeprefix("\ufeff")))
    if set(reader.fieldnames or ()) != set(CASH_COLUMNS) or len(
        reader.fieldnames or ()
    ) != len(CASH_COLUMNS):
        raise ValueError("Use the posted Treasury cash template columns.")

    receipts = []
    seen = set()
    for row in reader:
        try:
            if None in row or any(value is None for value in row.values()):
                raise ValueError("Column count differs from the template.")
            fields = {key: value.strip() for key, value in row.items()}
            amount = Decimal(fields.pop("amount"))
            if not amount.is_finite() or amount != amount.quantize(CENT):
                raise ValueError("Cash amount must be in dollars and cents.")
            due = date.fromisoformat(fields.pop("due_date"))
            posted = date.fromisoformat(fields.pop("posted_date"))
            receipt = PostedCash(
                **fields, due_date=due, posted_date=posted, amount=amount
            )
            if (
                not receipt.account
                or not receipt.transaction_id
                or not re.fullmatch(r"[A-Z0-9]{9}", receipt.cusip)
                or receipt.kind not in {"principal", "coupon", "purchase", "sale"}
            ):
                raise ValueError(
                    "Check the account, CUSIP, transaction ID and payment kind."
                )
            if receipt.kind == "purchase":
                if amount >= 0:
                    raise ValueError("Purchase amount must be negative.")
            elif amount <= 0:
                raise ValueError("Receipt amount must be positive.")
            key = (receipt.account, receipt.transaction_id, receipt.cusip, receipt.kind)
            if key in seen:
                raise ValueError("Duplicate posted receipt.")
        except (InvalidOperation, ValueError) as error:
            raise ValueError(
                f"Posted Treasury cash CSV line {reader.line_num}: {error}"
            ) from error
        seen.add(key)
        receipts.append(receipt)
    return tuple(receipts)


def reconcile_receipts(
    scheduled: tuple[CashReceipt, ...],
    posted: tuple[PostedCash, ...],
    *,
    from_date: date,
    through_date: date,
    lots: tuple[TreasuryLot, ...] = (),
    sales: tuple[TreasurySale, ...] = (),
) -> tuple[CashCheck, ...]:
    if through_date < from_date:
        raise ValueError("The reconciliation end date must follow its start date.")

    expected = defaultdict(Decimal)
    for event in scheduled:
        if from_date <= event.day <= through_date:
            for kind, amount in (
                ("principal", event.principal),
                ("coupon", event.coupon),
            ):
                if amount:
                    expected[event.day, event.account, event.cusip, kind] += amount

    for lot in lots:
        if from_date <= lot.settlement_date <= through_date:
            expected[lot.settlement_date, lot.account, lot.cusip, "purchase"] -= (
                lot.settlement_cost
            )

    for sale in sales:
        if from_date <= sale.settlement_date <= through_date:
            expected[sale.settlement_date, sale.account, sale.cusip, "sale"] += (
                sale.net_proceeds
            )

    actual = defaultdict(Decimal)
    for receipt in posted:
        if (
            from_date <= receipt.due_date <= through_date
            and receipt.posted_date <= through_date
        ):
            actual[receipt.due_date, receipt.account, receipt.cusip, receipt.kind] += (
                receipt.amount
            )

    checks = []
    for key in sorted(expected.keys() | actual.keys()):
        scheduled_amount = expected.get(key, ZERO)
        posted_amount = actual.get(key, ZERO)
        cash_type = key[-1] if key[-1] in {"purchase", "sale"} else "receipt"
        if scheduled_amount == posted_amount:
            status = "Matched"
        elif not scheduled_amount:
            status = f"Unmatched {cash_type}"
        elif not posted_amount:
            status = f"Missing {cash_type}"
        else:
            status = "Amount differs"
        checks.append(CashCheck(*key, scheduled_amount, posted_amount, status))
    return tuple(checks)

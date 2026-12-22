"""Match Schwab transaction export debits to confirmed Treasury purchases."""

import csv
from collections import defaultdict
from datetime import datetime
from decimal import Decimal, InvalidOperation
from io import StringIO

from campaigniq.treasury_ladder import CENT, TreasuryLot
from campaigniq.treasury_reconciliation import PostedCash

_COLUMNS = {
    "Date",
    "Action",
    "Symbol",
    "Description",
    "Quantity",
    "Price",
    "Fees & Comm",
    "Amount",
}


def read_treasury_purchase_debits(
    text: str, account: str, lots: tuple[TreasuryLot, ...]
) -> tuple[PostedCash, ...]:
    reader = csv.DictReader(StringIO(text.removeprefix("\ufeff")))
    fields = reader.fieldnames or []
    if len(fields) != len(_COLUMNS) or set(fields) != _COLUMNS:
        raise ValueError("Use the Schwab Transactions CSV export.")
    candidates = defaultdict(list)
    for lot in lots:
        if lot.account == account:
            candidates[lot.trade_date, lot.cusip, lot.face].append(lot)
    symbols = {cusip for _, cusip, _ in candidates}
    matched = set()
    debits = []
    for row in reader:
        try:
            if None in row or any(value is None for value in row.values()):
                raise ValueError("Invalid transaction row.")
            cusip = row["Symbol"].strip().upper()
            if row["Action"].strip() != "Buy" or cusip not in symbols:
                continue
            trade_date = datetime.strptime(row["Date"].strip(), "%m/%d/%Y").date()
            face = Decimal(row["Quantity"].strip().replace(",", ""))
            if not face.is_finite() or face <= 0:
                raise ValueError("Invalid Treasury purchase quantity.")
            options = candidates.get((trade_date, cusip, face), ())
            if len(options) != 1 or options[0] in matched:
                raise ValueError(f"Purchase for {cusip} does not match a unique lot.")
            lot = options[0]
            amount = Decimal(row["Amount"].strip().replace("$", "").replace(",", ""))
            if not amount.is_finite() or amount >= 0 or amount != amount.quantize(CENT):
                raise ValueError(
                    "Treasury purchase amount must be a debit in dollars and cents."
                )
            matched.add(lot)
            # This export has no posting date. Use settlement only for the
            # purchase comparison, never as proof of when cash posted.
            debits.append(
                PostedCash(
                    account,
                    cusip,
                    lot.transaction_id,
                    lot.settlement_date,
                    lot.settlement_date,
                    "purchase",
                    amount,
                )
            )
        except (ValueError, InvalidOperation) as error:
            raise ValueError(
                f"Schwab Transactions CSV line {reader.line_num}: {error}"
            ) from error
    if not debits:
        raise ValueError("No matching Treasury purchases found for this account.")
    return tuple(debits)

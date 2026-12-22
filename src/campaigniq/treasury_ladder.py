"""Projected cash receipts for open U.S. Treasury bill and fixed-rate note lots."""

import csv
import re
from calendar import monthrange
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from io import StringIO

COLUMNS = (
    "account",
    "transaction_id",
    "cusip",
    "kind",
    "trade_date",
    "settlement_date",
    "maturity",
    "face",
    "clean_cost",
    "accrued_paid",
    "fees",
    "coupon_pct",
)
SALE_COLUMNS = (
    "account",
    "cusip",
    "purchase_id",
    "sale_id",
    "settlement_date",
    "first_affected_payment",
    "face_sold",
    "net_proceeds",
)
ZERO = Decimal(0)
CENT = Decimal("0.01")


@dataclass(frozen=True)
class TreasuryLot:
    account: str
    transaction_id: str
    cusip: str
    kind: str
    trade_date: date
    settlement_date: date
    maturity: date
    face: Decimal
    clean_cost: Decimal
    accrued_paid: Decimal
    fees: Decimal
    coupon_pct: Decimal

    @property
    def settlement_cost(self) -> Decimal:
        return self.clean_cost + self.accrued_paid + self.fees


@dataclass(frozen=True)
class CashReceipt:
    day: date
    account: str
    cusip: str
    principal: Decimal
    coupon: Decimal

    @property
    def total(self) -> Decimal:
        return self.principal + self.coupon


def read_open_treasury_lots(text: str) -> tuple[TreasuryLot, ...]:
    """Validate a normalized, user-supplied CSV of original purchase lots."""
    reader = csv.DictReader(StringIO(text.removeprefix("\ufeff")))
    fields = reader.fieldnames or []
    if len(fields) != len(COLUMNS) or set(fields) != set(COLUMNS):
        raise ValueError("Use the Treasury lot template columns.")
    lots = []
    seen = set()
    for record in reader:
        try:
            if None in record or any(value is None for value in record.values()):
                raise ValueError("Column count differs from the template.")
            values = {name: value.strip() for name, value in record.items()}
            for name in ("trade_date", "settlement_date", "maturity"):
                values[name] = date.fromisoformat(values[name])
            for name in ("face", "clean_cost", "accrued_paid", "fees", "coupon_pct"):
                value = Decimal(values[name])
                if not value.is_finite() or value < 0:
                    raise ValueError(
                        "Amounts and rates must be finite and nonnegative."
                    )
                if name != "coupon_pct" and value != value.quantize(CENT):
                    raise ValueError("Cash amounts must be in dollars and cents.")
                values[name] = value
            lot = TreasuryLot(**values)
            if (
                not lot.account
                or not lot.transaction_id
                or not re.fullmatch(r"[A-Z0-9]{9}", lot.cusip)
                or not lot.trade_date <= lot.settlement_date < lot.maturity
                or min(lot.face, lot.clean_cost) <= 0
            ):
                raise ValueError(
                    "Check the account, transaction ID, CUSIP, dates and costs."
                )
            if lot.kind == "bill":
                if lot.coupon_pct != 0 or lot.accrued_paid != 0:
                    raise ValueError(
                        "A bill must have zero coupon and accrued interest."
                    )
            elif lot.kind != "note" or not 0 < lot.coupon_pct <= 100:
                raise ValueError(
                    "Use bill or note and enter note coupon as a percentage."
                )
            key = (lot.account, lot.transaction_id, lot.cusip)
            if key in seen:
                raise ValueError("Duplicate account, transaction ID and CUSIP.")
        except (InvalidOperation, ValueError) as error:
            raise ValueError(f"Treasury CSV line {reader.line_num}: {error}") from error
        lots.append(lot)
        seen.add(key)
    if not lots:
        raise ValueError("Add at least one Treasury purchase lot.")
    return tuple(lots)


@dataclass(frozen=True)
class TreasurySale:
    account: str
    cusip: str
    purchase_id: str
    sale_id: str
    settlement_date: date
    first_affected_payment: date
    face_sold: Decimal
    net_proceeds: Decimal


def read_treasury_sales(
    text: str, lots: tuple[TreasuryLot, ...]
) -> tuple[TreasurySale, ...]:
    """Read broker-confirmed allocations against the original purchase lots."""
    reader = csv.DictReader(StringIO(text.removeprefix("\ufeff")))
    fields = reader.fieldnames or []
    if len(fields) != len(SALE_COLUMNS) or set(fields) != set(SALE_COLUMNS):
        raise ValueError("Use the Treasury sale template columns.")
    remaining = {(lot.account, lot.cusip, lot.transaction_id): lot.face for lot in lots}
    lot_by_key = {(lot.account, lot.cusip, lot.transaction_id): lot for lot in lots}
    payment_dates = {
        key: {event.day for event in project_receipts((lot,))}
        for key, lot in lot_by_key.items()
    }
    seen = set()
    sales = []
    for row in reader:
        try:
            if None in row or any(value is None for value in row.values()):
                raise ValueError("Column count differs from the template.")
            values = {name: value.strip() for name, value in row.items()}
            for name in ("settlement_date", "first_affected_payment"):
                values[name] = date.fromisoformat(values[name])
            for name in ("face_sold", "net_proceeds"):
                amount = Decimal(values[name])
                if (
                    not amount.is_finite()
                    or amount <= 0
                    or amount != amount.quantize(CENT)
                ):
                    raise ValueError(
                        "Face sold and net proceeds must be positive dollar amounts."
                    )
                values[name] = amount
            sale = TreasurySale(**values)
            key = (sale.account, sale.cusip, sale.purchase_id)
            lot = lot_by_key.get(key)
            if lot is None:
                raise ValueError("Sale does not match a purchase lot in this account.")
            sale_key = (key, sale.sale_id)
            if not sale.sale_id or sale_key in seen:
                raise ValueError(
                    "Sale ID is missing or repeated for this purchase lot."
                )
            if (
                not lot.settlement_date <= sale.settlement_date < lot.maturity
                or sale.first_affected_payment < sale.settlement_date
                or sale.first_affected_payment not in payment_dates[key]
            ):
                raise ValueError(
                    "Check the settlement and first affected payment dates."
                )
            if sale.face_sold > remaining[key]:
                raise ValueError("Total face sold exceeds the original purchase face.")
        except (InvalidOperation, ValueError) as error:
            raise ValueError(
                f"Treasury sales CSV line {reader.line_num}: {error}"
            ) from error
        remaining[key] -= sale.face_sold
        seen.add(sale_key)
        sales.append(sale)
    return tuple(sales)


def _coupon_date(maturity: date, half_years_before: int) -> date:
    year, month = divmod(
        maturity.year * 12 + maturity.month - 1 - 6 * half_years_before, 12
    )
    month += 1
    last_day = monthrange(year, month)[1]
    if maturity.day == monthrange(maturity.year, maturity.month)[1]:
        return date(year, month, last_day)
    return date(year, month, min(maturity.day, last_day))


def project_receipts(
    lots: tuple[TreasuryLot, ...],
    *,
    from_date: date | None = None,
    sales: tuple[TreasurySale, ...] = (),
) -> tuple[CashReceipt, ...]:
    """List contractual receipts after applying confirmed sales to each payment."""
    events = []
    for lot in lots:
        if from_date is not None and lot.maturity < from_date:
            continue
        lot_sales = [
            sale
            for sale in sales
            if (sale.account, sale.cusip, sale.purchase_id)
            == (lot.account, lot.cusip, lot.transaction_id)
        ]
        intervals = 0
        day = lot.maturity
        while day > lot.settlement_date and (from_date is None or day >= from_date):
            face = lot.face - sum(
                sale.face_sold
                for sale in lot_sales
                if sale.first_affected_payment <= day
            )
            if face:
                coupon = (face * lot.coupon_pct / 200).quantize(CENT, ROUND_HALF_UP)
                principal = face if intervals == 0 else ZERO
                events.append(
                    CashReceipt(day, lot.account, lot.cusip, principal, coupon)
                )
            if lot.kind == "bill":
                break
            intervals += 1
            day = _coupon_date(lot.maturity, intervals)
    return tuple(
        sorted(events, key=lambda event: (event.day, event.account, event.cusip))
    )

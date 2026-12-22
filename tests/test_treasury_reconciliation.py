from datetime import date
from decimal import Decimal

import pytest

from campaigniq.treasury_ladder import CashReceipt, TreasuryLot, project_receipts
from campaigniq.treasury_reconciliation import (
    CASH_COLUMNS,
    read_posted_cash,
    reconcile_receipts,
)

HEADER = ",".join(CASH_COLUMNS) + "\n"
DUE = date(2027, 3, 31)
THROUGH = date(2027, 4, 2)
MATURITY = CashReceipt(DUE, "IRA", "91282CPB1", Decimal(400000), Decimal(7000))


def test_cash_review_matches_each_component_and_isolates_accounts():
    posted = read_posted_cash(
        HEADER
        + (
            "IRA,91282CPB1,1,2027-03-31,2027-04-01,principal,400000.00\n"
            "IRA,91282CPB1,1,2027-03-31,2027-04-01,coupon,6900.00\n"
            "Brokerage,91282CPB1,1,2027-03-31,2027-04-01,coupon,100.00\n"
        )
    )
    checks = reconcile_receipts(
        (MATURITY,), posted, from_date=DUE, through_date=THROUGH
    )
    assert [(item.account, item.kind, item.status) for item in checks] == [
        ("Brokerage", "coupon", "Unmatched receipt"),
        ("IRA", "coupon", "Amount differs"),
        ("IRA", "principal", "Matched"),
    ]


def test_late_posting_is_missing_as_of_cutoff():
    posted = read_posted_cash(
        HEADER + "IRA,91282CPB1,1,2027-03-31,2027-04-01,coupon,7000.00\n"
    )
    checks = reconcile_receipts((MATURITY,), posted, from_date=DUE, through_date=DUE)
    assert {item.status for item in checks} == {"Missing receipt"}
    assert all(item.posted == 0 for item in checks)


def test_duplicate_posting_is_rejected():
    entry = "IRA,91282CPB1,1,2027-03-31,2027-04-01,coupon,7000.00\n"
    with pytest.raises(ValueError, match="Duplicate posted receipt"):
        read_posted_cash(HEADER + entry * 2)


@pytest.mark.parametrize(
    ("amount", "status"),
    [
        ("-399541.10", "Matched"),
        ("-396541.10", "Amount differs"),
        (None, "Missing purchase"),
    ],
)
def test_purchase_settlement_includes_accrued_interest_and_fees(amount, status):
    lot = TreasuryLot(
        account="IRA",
        transaction_id="trade-1",
        cusip="91282CPB1",
        kind="note",
        trade_date=date(2026, 12, 16),
        settlement_date=date(2026, 12, 17),
        maturity=date(2027, 9, 30),
        face=Decimal("400000"),
        clean_cost=Decimal("396540.10"),
        accrued_paid=Decimal("3000"),
        fees=Decimal("1"),
        coupon_pct=Decimal("3.5"),
    )
    posted = ()
    if amount is not None:
        posted = read_posted_cash(
            HEADER + f"IRA,91282CPB1,cash-1,2026-12-17,2026-12-17,purchase,{amount}\n"
        )

    receipts = project_receipts((lot,))
    checks = reconcile_receipts(
        receipts,
        posted,
        from_date=lot.trade_date,
        through_date=lot.settlement_date,
        lots=(lot,),
    )
    assert len(checks) == 1
    assert checks[0].kind == "purchase"
    assert checks[0].expected == Decimal("-399541.10")
    assert checks[0].status == status
    assert all(
        receipt.total > 0 and receipt.day > lot.settlement_date for receipt in receipts
    )


def test_purchase_csv_rejects_positive_cash():
    with pytest.raises(ValueError, match="Purchase amount must be negative"):
        read_posted_cash(
            HEADER + "IRA,91282CPB1,cash-1,2026-12-17,2026-12-17,purchase,1.00\n"
        )

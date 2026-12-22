from datetime import date
from decimal import Decimal

import pytest

from campaigniq.treasury_ladder import CashReceipt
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

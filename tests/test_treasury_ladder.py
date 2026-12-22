from datetime import date
from decimal import Decimal

import pytest

from campaigniq.treasury_ladder import (
    COLUMNS,
    project_receipts,
    read_open_treasury_lots,
)

PURCHASES = (
    ",".join(COLUMNS)
    + """
Brokerage,bill-1,912797WM5,bill,2026-12-16,2026-12-17,2027-04-01,400000,394972,0,0,0
IRA,bill-2,912797XM4,bill,2026-12-16,2026-12-17,2027-06-17,400000,391063.80,0,0,0
IRA,note-1,91282CPB1,note,2026-12-16,2026-12-17,2027-09-30,400000,396541.10,3000,0,3.5
Brokerage,note-2,91282CMB4,note,2026-12-16,2026-12-17,2027-12-15,300000,298086,65.93,0,4
"""
)


def test_four_lots_reconcile_principal_coupon_and_settlement_cost():
    lots = read_open_treasury_lots(PURCHASES)
    payments = project_receipts(lots, from_date=date(2026, 12, 22))
    assert [
        (p.day.isoformat(), p.account, p.principal, p.coupon) for p in payments
    ] == [
        ("2027-03-31", "IRA", 0, 7000),
        ("2027-04-01", "Brokerage", 400000, 0),
        ("2027-06-15", "Brokerage", 0, 6000),
        ("2027-06-17", "IRA", 400000, 0),
        ("2027-09-30", "IRA", 400000, 7000),
        ("2027-12-15", "Brokerage", 300000, 6000),
    ]
    cost = sum(lot.settlement_cost for lot in lots)
    assert cost == Decimal("1483728.83")
    assert sum(p.total for p in payments) - cost == Decimal("42271.17")


def test_maturity_on_preview_date_is_included():
    lots = read_open_treasury_lots(PURCHASES)
    assert [p.total for p in project_receipts(lots, from_date=date(2027, 12, 15))] == [
        306000
    ]


def test_repeat_lot_is_rejected():
    with pytest.raises(ValueError, match="Duplicate"):
        read_open_treasury_lots(PURCHASES + PURCHASES.splitlines()[-1] + "\n")

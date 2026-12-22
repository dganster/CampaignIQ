from dataclasses import replace
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

from campaigniq.statement_income import StatementIncome
from campaigniq.ui.income_performance import reporting_period_statement_result


def month(start, end, opening, closing, deposits=0, withdrawals=0):
    zero = Decimal(0)
    income = StatementIncome(
        start,
        end,
        zero,
        zero,
        zero,
        zero,
        zero,
        zero,
        Decimal(deposits),
        Decimal(withdrawals),
        zero,
        zero,
        zero,
        (),
        Decimal(opening),
        Decimal(closing),
    )
    return SimpleNamespace(
        period_start=start,
        period_end=end,
        statement_income=income,
        statement_income_status="verified",
    )


def test_reporting_period_return_uses_opening_and_ending_values():
    jan = month(date(2026, 1, 1), date(2026, 1, 31), 100, 110)
    feb = month(date(2026, 2, 1), date(2026, 2, 28), 110, 121)
    assert reporting_period_statement_result([jan, feb]) == (21, Decimal("0.21"))

    feb.statement_income = replace(feb.statement_income, deposits=Decimal(10))
    assert reporting_period_statement_result([jan, feb]) == (11, None)


def test_reporting_period_return_rejects_missing_or_discontinuous_values():
    jan = month(date(2026, 1, 1), date(2026, 1, 31), 100, 110)
    feb = month(date(2026, 2, 1), date(2026, 2, 28), 111, 121)
    mar = month(date(2026, 3, 1), date(2026, 3, 31), 110, 121)
    assert reporting_period_statement_result([jan, feb]) == (None, None)
    assert reporting_period_statement_result([jan, mar]) == (None, None)

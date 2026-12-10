"""Synthetic statement/export fixture for the OCC 60200 monthly review."""

from dataclasses import replace
from datetime import datetime
from decimal import Decimal

import pytest

from campaigniq.domain.lot import Lot
from campaigniq.domain.lot_book import LotBook
from campaigniq.domain.position_event_kind import PositionEventKind
from campaigniq.domain.realized_lot_attributor import RealizedLotAttributor
from campaigniq.import_pipeline import PeriodImportPipeline
from campaigniq.importers.schwab.cost_dividend_evidence import (
    DECEMBER,
    END,
    JANUARY,
    START,
    _contract,
)

EXPORT = """Account Statement

Cash Balance
DATE,TIME,TYPE,REF #,DESCRIPTION,Misc Fees,Commissions & Fees,AMOUNT,BALANCE

Account Trade History
,Exec Time,Spread,Side,Qty,Pos Effect,Symbol,Exp,Strike,Type,Price,Net Price,Order Type
,11/4/26 11:06:04,VERTICAL,BUY,+2,TO CLOSE,COST,18 DEC 26,935,PUT,10.00,2.00,LMT
,,,SELL,-2,TO OPEN,COST,18 DEC 26,955,PUT,12.00,CREDIT,
,11/16/26 11:06:04,VERTICAL,BUY,+2,TO CLOSE,COST,18 DEC 26,955,PUT,5.00,8.23,LMT
,,,SELL,-2,TO OPEN,COST,18 DEC 26,1030,PUT,13.23,CREDIT,
,11/27/26 11:06:04,DIAGONAL,BUY,+2,TO CLOSE,COST,18 DEC 26,1030,PUT,8.03,2.97,LMT
,,,SELL,-2,TO OPEN,COST,15 JAN 27,1040,PUT,11.00,CREDIT,

Forex Statements
,Date,Time,Type,Ref #,Description,Commissions & Fees,Amount,Amount(USD),Balance

"""
STATEMENT = """Statement Period
November 1-30, 2026
Transaction Details
11/05 Purchase Cover Short COST PUT COSTCO WHSL$965 2.0000 10.0000 1.32 (2,001.32)
      12/18/2026 EXP 12/18/26
      965.00 P
      Sale Short Sale COST PUT COSTCO WHSL$985 (2.0000) 12.0000 1.32 2,398.68
      12/18/2026 EXP 12/18/26
      985.00 P
11/17 Purchase Cover Short COST PUT COSTCO WHSL$985 2.0000 5.0000 1.32 (1,001.32)
      12/18/2026 EXP 12/18/26
      985.00 P
      Sale Short Sale COST PUT COSTCO WHSL$1060 (2.0000) 13.2300 1.37 2,644.63
      12/18/2026 EXP 12/18/26
      1060.00 P
11/30 Purchase Cover Short COST PUT COSTCO WHSL$1030 2.0000 8.0300 1.32 (1,607.32)
      12/18/2026 EXP 12/18/26
      1030.00 P
      Sale Short Sale COST PUT COSTCO WHSL$1040 (2.0000) 11.0000 1.32 2,198.68
      01/15/2027 EXP 01/15/27
      1040.00 P
"""
REALIZED = """Realized Gain / Loss
Reporting Period
11/01/2026 to 11/30/2026
COST 12/18/2026 935.00 P 11/04/2026 2 $10.00 FIFO $2,500.00 $2,001.32 +$498.68
COST 12/18/2026 955.00 P 11/16/2026 2 $5.00 FIFO $2,398.68 $1,001.32 +$1,397.36
COST 12/18/2026 1030.00 P 11/27/2026 2 $8.03 FIFO $2,644.63 $1,607.32 +$1,037.31
"""


def run(tmp_path, *, statement=STATEMENT, export=EXPORT, opening=None):
    tos = tmp_path / "trade.csv"
    tos.write_text(export)
    realized = tmp_path / "realized.txt"
    realized.write_text(REALIZED)
    if opening is None:
        opening = LotBook()
        opening.seed(
            Lot(
                "carried",
                _contract(DECEMBER, 965),
                Decimal(-2),
                datetime(2026, 10, 15),
                Decimal(2500),
                campaign_id="COST-CAMPAIGN",
            )
        )
    result = PeriodImportPipeline().run(
        period_start=START,
        period_end=END,
        thinkorswim_trade_history=tos,
        carried_opening_lot_book=opening,
        expiration_lines=(statement.splitlines(),),
        realized_gain_loss_report=realized,
    )
    assert tos.read_text() == export
    assert realized.read_text() == REALIZED
    return result


def test_monthly_review_preserves_trade_date_and_occ_event(tmp_path):
    result = run(tmp_path)
    assert [leg.instrument.strike for trade in result.trades for leg in trade.legs] == [
        965,
        985,
        985,
        1060,
        1030,
        1040,
    ]
    (event,) = result.position_events
    assert event.kind is PositionEventKind.OPTION_STRIKE_ADJUSTMENT
    assert event.occurred_at == datetime(2026, 11, 24)
    assert result.attribution_events == (event,)
    (lot,) = result.ending_lot_book.lots(_contract(JANUARY, 1040))
    assert lot.quantity == -2
    assert result.ending_lot_book.instruments() == (_contract(JANUARY, 1040),)
    assert [r.instrument.strike for r in result.realized_gain_loss] == [965, 985, 1030]
    rows = RealizedLotAttributor(result.opening_lot_book.clone()).attribute(
        list(result.trades),
        list(result.realized_gain_loss),
        list(result.attribution_events),
    )
    assert len(rows) == 3
    assert rows[-1].record.gain_loss == Decimal("1037.31")
    assert rows[-1].record.expected_gain_loss == Decimal("1037.31")
    repeated = run(tmp_path)
    assert repeated.position_events == (event,)
    assert repeated.ending_lot_book.lots(_contract(JANUARY, 1040)) == (lot,)


def test_adjustment_preserves_lot_basis_and_rejects_duplicate(tmp_path):
    (event,) = run(tmp_path).position_events
    before, after = [change.instrument for change in event.changes]
    book = LotBook()
    original = Lot(
        "original",
        before,
        Decimal(-2),
        datetime(2026, 11, 16),
        Decimal("2644.63"),
        "broker",
        "campaign",
    )
    book.seed(original)
    assert book.apply_event(event) == ()
    assert book.lots(after) == (replace(original, instrument=after),)
    with pytest.raises(ValueError, match="unique carried lots"):
        book.apply_event(event)
    assert book.lots(after) == (replace(original, instrument=after),)


@pytest.mark.parametrize(
    "statement",
    [
        STATEMENT.replace("November 1-30", "October 1-31"),
        STATEMENT.replace("13.2300 1.37 2,644.63", "13.2400 1.37 2,646.63"),
        STATEMENT.replace("1060.00 P", "1030.00 P"),
        STATEMENT.replace("11/17 Purchase", "11/18 Purchase"),
        STATEMENT.replace(
            "2.0000 8.0300 1.32 (1,607.32)", "1.0000 8.0300 1.32 (804.32)"
        ),
    ],
)
def test_conflicting_statement_refuses_repair(tmp_path, statement):
    with pytest.raises(ValueError, match="COST"):
        run(tmp_path, statement=statement)


def test_unverified_export_still_fails(tmp_path):
    with pytest.raises(ValueError, match="requires the original brokerage statement"):
        run(tmp_path, statement="")


def test_review_month_preview_checks_independent_inventory_and_does_not_publish(
    tmp_path,
):
    from campaigniq.import_contract import MonthlyInputRole as Role
    from campaigniq.import_preflight import prepare_monthly_import
    from campaigniq.monthly_import_execution import execute_monthly_import
    from campaigniq.persistence.authoritative_lot_state import (
        save_authoritative_lot_state,
    )

    state = tmp_path / "state"
    state.mkdir()
    opening = LotBook()
    opening.seed(
        Lot(
            "prior",
            _contract(DECEMBER, 965),
            Decimal(-2),
            datetime(2026, 10, 15),
            Decimal(2500),
        )
    )
    save_authoritative_lot_state(
        state,
        period_end=START.replace(month=10, day=31),
        lot_book=opening,
    )
    original_state = {
        str(p.relative_to(state)): p.read_bytes()
        for p in state.rglob("*")
        if p.is_file()
    }
    closing = (
        STATEMENT
        + """
Positions - Options
COST PUT COSTCO (2.0000) S 8.00000 (1,600.00) (2,198.68) 598.68
     $1040 EXP 01/15/27
Total Options
"""
    )
    documents = {
        Role.THINKORSWIM_TRADE_HISTORY: EXPORT,
        Role.SCHWAB_REALIZED_GAIN_LOSS: REALIZED,
        Role.SCHWAB_CLOSING_POSITION_SNAPSHOT: closing,
    }
    paths = {}
    for role, content in documents.items():
        path = tmp_path / role.value
        path.write_text(content)
        paths[role] = path
    for expected in (True, False):
        preflight = prepare_monthly_import(
            2026,
            11,
            authoritative_state_root=state,
            supplied_inputs=paths,
            forex_applicable=False,
            crypto_applicable=False,
        )
        assert preflight.ready, [
            (v.role.value, v.message) for v in preflight.validations if not v.valid
        ]
        result = execute_monthly_import(
            preflight,
            authoritative_state_root=state,
            supplied_inputs=paths,
            preview_only=True,
        )
        assert result.closing_reconciliation.reconciled is expected
        assert not result.finalized
        assert {
            str(p.relative_to(state)): p.read_bytes()
            for p in state.rglob("*")
            if p.is_file()
        } == original_state
        if expected:
            assert all(
                paths[role].read_text() == content
                for role, content in documents.items()
            )
            paths[Role.SCHWAB_CLOSING_POSITION_SNAPSHOT].write_text(
                closing.replace("$1040 EXP 01/15/27", "$1045 EXP 01/15/27")
            )


def test_statement_strike_can_wrap_to_the_expiration_line(tmp_path):
    wrapped = STATEMENT
    for strike in (1060, 1030, 1040):
        row, continuation = wrapped.split(f'WHSL${strike}', 1)
        amounts, rest = continuation.split('\n', 1)
        contract_date, expiration = rest.lstrip().split(' EXP ', 1)
        wrapped = f'{row}WHSL{amounts}\n      {contract_date} NEW${strike} EXP {expiration}'

    result = run(tmp_path, statement=wrapped)
    assert result.position_events[0].kind is PositionEventKind.OPTION_STRIKE_ADJUSTMENT

    conflicting = wrapped.replace('NEW$1060 EXP', 'NEW$1030 EXP')
    with pytest.raises(ValueError, match='COST statement trade details disagree'):
        run(tmp_path, statement=conflicting)

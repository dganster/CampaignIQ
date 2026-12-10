"""Reconcile the verified November 2026 COST roll sequence without editing sources.

OCC memo 60200: COST strikes fall by $30 on November 24, with unchanged
contract quantity and deliverable. This adapter covers the observed roll
sequence only; it is not a generic exception for mismatched options data.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal

from campaigniq.domain.lot_book import LotBook
from campaigniq.domain.option_contract import OptionContract
from campaigniq.domain.option_leg import OptionLeg
from campaigniq.domain.option_type import OptionType
from campaigniq.domain.position_effect import PositionEffect
from campaigniq.domain.position_event import PositionChange, PositionEvent
from campaigniq.domain.position_event_kind import PositionEventKind
from campaigniq.domain.side import Side
from campaigniq.importers.schwab.option_assignment_section_reader import (
    _read_statement_period,
)

START, END = date(2026, 11, 1), date(2026, 11, 30)
EFFECTIVE = date(2026, 11, 24)
DECEMBER, JANUARY = date(2026, 12, 18), date(2027, 1, 15)
REDUCTION = Decimal(30)
QUANTITY = Decimal(2)
EXPECTED = (
    (4, DECEMBER, 965, False),
    (4, DECEMBER, 985, True),
    (16, DECEMBER, 985, False),
    (16, DECEMBER, 1060, True),
    (27, DECEMBER, 1030, False),
    (27, JANUARY, 1040, True),
)
_DAY = re.compile(r"^\s*(\d{2})/(\d{2})(?:\s|$)")
_ROW = re.compile(
    r"^\s*(?:\d{2}/\d{2}\s+)?(Sale\s+Short Sale|Purchase\s+Cover Short)"
    r"\s+COST\s+(.*?\bPUT\b.*?)\s+"
    r"(?:EXP\s+)?(\(?[\d,]+\.\d+\)?)\s+([\d,]+\.\d+)\s+"
    r"([\d,]+\.\d+)\s+(\(?[\d,]+\.\d+\)?)(?:\s|$)"
)
_EXPIRATION = re.compile(r"\bEXP\s+(\d{2}/\d{2}/(?:\d{4}|\d{2}))\b")
_FULL_CONTRACT_DATE = re.compile(r"\b(\d{2}/\d{2}/\d{4})\b")
_DESCRIPTION_STRIKE = re.compile(r"\$([\d,]+(?:\.\d+)?)(?=\s|$)")
_DETAIL = re.compile(r"\b([\d,]+\.\d+)\s+P\b")


def _number(value):
    return Decimal(value.replace(",", "").replace("(", "-").replace(")", ""))


def _contract(expiration, strike):
    return OptionContract("COST", expiration, Decimal(strike), OptionType.PUT)


def _next_business_day(day):
    day += timedelta(days=1)
    while day.weekday() >= 5:
        day += timedelta(days=1)
    return day


def _statement_rows(lines):
    active = False
    activity_day = None
    rows = []
    for index, line in enumerate(lines):
        heading = line.strip()
        if heading.startswith("Transaction Details"):
            if not active:
                activity_day = None
            active = True
            continue
        if heading.startswith(
            (
                "Total Transactions",
                "Pending / Open Activity",
                "Endnotes For Your Account",
            )
        ):
            active = False
        if not active:
            continue
        mark = _DAY.match(line)
        if mark:
            activity_day = date(START.year, int(mark[1]), int(mark[2]))
        match = _ROW.match(line)
        if match is None:
            continue
        action, description, quantity, price, fee, cash = match.groups()
        context = [line]
        for detail in lines[index + 1 : index + 4]:
            if _DAY.match(detail) or re.search(r"\b(?:Sale|Purchase)\b", detail):
                break
            context.append(detail)
        details = " ".join(context)
        expiration = {
            datetime.strptime(
                value, "%m/%d/%Y" if len(value) == 10 else "%m/%d/%y"
            ).date()
            for value in (
                *_EXPIRATION.findall(details),
                *_FULL_CONTRACT_DATE.findall(details),
            )
        }
        detail_strikes = {_number(value) for value in _DETAIL.findall(details)}
        descriptions = [description, *context[1:]]
        description_strikes = {
            _number(value)
            for part in descriptions
            for value in _DESCRIPTION_STRIKE.findall(part.split("Commission", 1)[0])
        }
        quantity, price, fee, cash = map(_number, (quantity, price, fee, cash))
        opening = action.startswith("Sale")
        if (
            activity_day is None
            or not START <= activity_day <= END
            or len(expiration) != 1
            or len(description_strikes) != 1
            or detail_strikes != description_strikes
            or quantity != (-QUANTITY if opening else QUANTITY)
            or price <= 0
            or fee < 0
            or cash
            != (-quantity * price * 100).quantize(
                Decimal(".01"), rounding=ROUND_HALF_UP
            )
            - fee
        ):
            raise ValueError("COST statement trade details disagree.")
        rows.append((activity_day, _contract(expiration.pop(), description_strikes.pop()), opening, price))
    return rows


@dataclass(frozen=True)
class CostDividendEvidence:
    closing_keys: tuple

    def adjustment(self, opening_book: LotBook, trades, other_events=()):
        """Check the sequence on a clone, and return one dated non-trade event."""
        if any(
            isinstance(change.instrument, OptionContract)
            and change.instrument.underlying in {"COST", "2COST"}
            for event in other_events
            for change in event.changes
        ):
            raise ValueError("Additional COST position events need separate review.")
        book = opening_book.clone()
        old, new = _contract(DECEMBER, 1060), _contract(DECEMBER, 1030)
        after = []
        for trade in trades:
            legs = tuple(
                leg
                for leg in trade.legs
                if isinstance(leg.instrument, OptionContract)
                and leg.instrument.underlying == "COST"
            )
            if not legs:
                continue
            days = {
                execution.executed_at.date()
                for leg in legs
                for execution in leg.executions
            }
            if len(days) != 1:
                raise ValueError("COST review requires a unique trade date per order.")
            cost_trade = replace(trade, legs=legs)
            if days.pop() < EFFECTIVE:
                book.apply_trade(cost_trade)
            else:
                after.append(cost_trade)
        remaining = {
            instrument
            for instrument in book.instruments()
            if isinstance(instrument, OptionContract)
            and instrument.underlying in {"COST", "2COST"}
        }
        if remaining != {old}:
            raise ValueError(
                "COST adjustment requires only the corroborated open series."
            )
        event = PositionEvent(
            PositionEventKind.OPTION_STRIKE_ADJUSTMENT,
            (PositionChange(old, QUANTITY), PositionChange(new, -QUANTITY)),
            datetime.combine(EFFECTIVE, datetime.min.time()),
        )
        book.apply_event(event)
        for trade in after:
            book.apply_trade(trade)
        return event

    def corroborate_realized(self, records):
        """Use the proven pre-event close identity in derived matching records."""
        rewritten = []
        seen = set()
        for record in records:
            matches = [
                (day, target)
                for day, target in self.closing_keys
                if record.closed_date in {day, _next_business_day(day)}
                and record.instrument
                in {target, replace(target, strike=target.strike - REDUCTION)}
            ]
            if not matches:
                rewritten.append(record)
                continue
            if len(matches) != 1 or matches[0] in seen or record.quantity != QUANTITY:
                raise ValueError(
                    "COST realized records do not identify a unique close."
                )
            seen.add(matches[0])
            rewritten.append(replace(record, instrument=matches[0][1]))
        return tuple(rewritten)


def corroborate_cost_dividend(trades, statements, *, start, end):
    """Require the complete trade-date sequence and independent statement rows."""
    if (start, end) != (START, END):
        return trades, None
    plan = {}
    for day, expiration, strike, opening in EXPECTED:
        executed = date(START.year, START.month, day)
        target = _contract(expiration, strike)
        alternatives = {target}
        if executed < EFFECTIVE:
            alternatives.add(replace(target, strike=target.strike - REDUCTION))
        for contract in alternatives:
            plan[(executed, contract, opening)] = target

    scoped = []
    for trade_index, trade in enumerate(trades):
        for leg_index, leg in enumerate(trade.legs):
            if isinstance(leg.instrument, OptionContract) and (
                leg.instrument.underlying in {"COST", "2COST"}
            ):
                scoped.append((trade_index, leg_index, leg))
    signatures = {
        (
            execution.executed_at.date().day,
            leg.instrument,
            leg.side,
            leg.position_effect,
        )
        for _, _, leg in scoped
        for execution in leg.executions
        if START <= execution.executed_at.date() <= END
    }
    if (
        27,
        _contract(DECEMBER, 1030),
        Side.BUY,
        PositionEffect.CLOSE,
    ) not in signatures or not any(
        (16, _contract(DECEMBER, strike), Side.SELL, PositionEffect.OPEN) in signatures
        for strike in (1060, 1030)
    ):
        return trades, None
    sources = [
        lines
        for lines in dict.fromkeys(tuple(lines) for lines in statements)
        if any(_ROW.match(line) for line in lines)
    ]
    if not sources:
        raise ValueError(
            "COST adjustment requires the original brokerage statement trades."
        )
    if len(sources) != 1 or _read_statement_period(list(sources[0])) != (START, END):
        raise ValueError("COST adjustment requires one matching November statement.")

    prices = {}
    corrected = {}
    closes = []
    for ti, li, leg in scoped:
        dates = {ex.executed_at.date() for ex in leg.executions}
        opening = leg.position_effect is PositionEffect.OPEN and leg.side is Side.SELL
        closing = leg.position_effect is PositionEffect.CLOSE and leg.side is Side.BUY
        if len(dates) != 1 or not (opening or closing):
            raise ValueError("COST statement does not corroborate the order direction.")
        day = dates.pop()
        target = plan.get((day, leg.instrument, opening))
        if target is None:
            raise ValueError("COST trade is outside the supported adjustment sequence.")
        if any(
            not ex.quantity.is_finite()
            or not ex.execution_price.is_finite()
            or not ex.quantity
            or (ex.quantity < 0) != opening
            or ex.execution_price <= 0
            for ex in leg.executions
        ):
            raise ValueError("Invalid COST execution facts.")
        quantity = sum(abs(ex.quantity) for ex in leg.executions)
        key = (day, target, opening)
        if quantity != QUANTITY or key in prices:
            raise ValueError("COST trade quantity or uniqueness is uncorroborated.")
        prices[key] = (
            sum(abs(ex.quantity) * ex.execution_price for ex in leg.executions)
            / quantity
        ).quantize(Decimal(".0001"), rounding=ROUND_HALF_UP)
        corrected[ti, li] = replace(
            leg, **{"contract" if isinstance(leg, OptionLeg) else "instrument": target}
        )
        if closing and day < EFFECTIVE:
            closes.append((day, target))

    rows = _statement_rows(sources[0])
    if len(prices) != len(EXPECTED) or len(rows) != len(prices):
        raise ValueError("The COST roll requires all six corroborated statement legs.")
    for posted, contract, opening, price in rows:
        matches = [
            key
            for key, expected_price in prices.items()
            if key[1:] == (contract, opening)
            and price == expected_price
            and posted in {key[0], _next_business_day(key[0])}
        ]
        if len(matches) != 1:
            raise ValueError(
                "COST statement date, contract or execution price disagrees."
            )
        del prices[matches[0]]
    return tuple(
        replace(
            trade,
            legs=tuple(
                corrected.get((ti, li), leg) for li, leg in enumerate(trade.legs)
            ),
        )
        if any((ti, li) in corrected for li in range(len(trade.legs)))
        else trade
        for ti, trade in enumerate(trades)
    ), CostDividendEvidence(tuple(closes))

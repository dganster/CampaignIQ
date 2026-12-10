"""Read Thinkorswim trade rows from a statement section."""

from campaigniq.sources.thinkorswim.section import Section

from .csv_columns import CsvColumns
from .trade_row import ThinkorswimTradeRow


class ThinkorswimTradeRowReader:
    """Reads Thinkorswim trade rows."""

    def read(self, section: Section, *, securities_only: bool = False) -> list[ThinkorswimTradeRow]:
        """Read trade rows from a section."""

        columns = section.columns()
        rows = section.rows()
        if securities_only:
            rows = _without_futures_orders(rows, columns)
        return [
            ThinkorswimTradeRow.from_csv(columns, row)
            for row in rows
        ]


def _without_futures_orders(rows: list[list[str]], columns: CsvColumns):
    """Exclude whole futures orders before parsing securities option dates."""
    execution = columns["Exec Time"]
    symbol = columns["Symbol"]
    expiration = columns["Exp"]
    orders = []
    for row in rows:
        if row[execution].strip():
            orders.append([])
        if not orders:
            raise ValueError("Trade row without preceding order header.")
        orders[-1].append(row)

    for order in orders:
        if not any(
            row[symbol].strip().startswith("/") or row[expiration].strip().startswith("/")
            for row in order
        ):
            yield from order

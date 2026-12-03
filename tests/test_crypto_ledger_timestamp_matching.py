from campaigniq.importers.thinkorswim.crypto_reader import _match_ledger_fills


def fill(timestamp, *, price="80000"):
    return dict(executed_at=timestamp, pair="BTC/USD", side="BUY",
                quantity="0.01", price_usd=price, principal_usd=None, fee_usd=None)


def ledger(timestamp, *, price="80000"):
    return dict(fill(timestamp, price=price), reference="example",
                principal_usd="800", fee_usd="3", trade_date="2026-11-04")


def test_unique_offset_preserves_exact_match_and_execution_time():
    fills = [fill("2026-11-04T08:07:06"), fill("2026-11-04T08:07:07", price="80100")]
    rows = [ledger("2026-11-04T08:07:07"), ledger("2026-11-04T08:07:07", price="80100")]
    assert _match_ledger_fills(fills, rows)
    assert fills[0]["executed_at"] == "2026-11-04T08:07:06"
    assert (fills[0]["principal_usd"], fills[0]["fee_usd"]) == ("800", "3")


def test_one_ledger_row_cannot_match_two_executions():
    fills = [fill("2026-11-04T08:07:06"), fill("2026-11-04T08:07:08")]
    assert not _match_ledger_fills(fills, [ledger("2026-11-04T08:07:07")])
    assert all(row["fee_usd"] is None for row in fills)


def test_offset_must_be_one_second_on_same_date():
    for timestamp in ("2026-11-04T23:59:57", "2026-11-05T00:00:00"):
        fills = [fill("2026-11-04T23:59:59")]
        assert not _match_ledger_fills(fills, [ledger(timestamp)])
        assert fills[0]["principal_usd"] is None

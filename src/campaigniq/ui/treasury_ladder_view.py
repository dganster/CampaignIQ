"""Treasury cash-flow preview in the Positions dashboard."""

from collections import defaultdict
from datetime import date
from decimal import Decimal

from campaigniq.importers.schwab.treasury_transactions import (
    read_treasury_purchase_debits,
)
from campaigniq.treasury_ladder import (
    COLUMNS,
    SALE_COLUMNS,
    project_receipts,
    read_open_treasury_lots,
    read_treasury_sales,
)
from campaigniq.treasury_reconciliation import (
    CASH_COLUMNS,
    read_posted_cash,
    reconcile_receipts,
)
from campaigniq.ui.income_performance import money


def show_treasury_ladder(st):
    with st.expander("Treasury maturity and coupon ladder"):
        st.caption(
            "Upload the original Treasury bill and fixed-rate note purchase lots. "
            "Use account labels to view the brokerage account and IRA together."
        )
        st.download_button(
            "Download lot template",
            ",".join(COLUMNS) + "\n",
            "treasury-lots.csv",
            "text/csv",
            key="treasury_lot_template",
        )
        upload = st.file_uploader(
            "Treasury purchase lots", type=["csv"], key="treasury_lots"
        )
        if upload is None:
            return
        st.download_button(
            "Download sale template",
            ",".join(SALE_COLUMNS) + "\n",
            "treasury-sales.csv",
            "text/csv",
            key="treasury_sale_template",
        )
        sales_upload = st.file_uploader(
            "Treasury sales (optional)", type=["csv"], key="treasury_sales"
        )
        st.caption(
            "Use the original purchase ID for each sale allocation. Enter the net "
            "proceeds allocated to that lot and the first scheduled payment the "
            "sold face is no longer entitled to receive."
        )
        try:
            lots = read_open_treasury_lots(upload.getvalue().decode("utf-8-sig"))
            sales = ()
            if sales_upload is not None:
                sales = read_treasury_sales(
                    sales_upload.getvalue().decode("utf-8-sig"), lots
                )
        except (UnicodeError, ValueError) as error:
            st.error(str(error))
            return

        from_date = st.date_input(
            "Show cash receipts from", date.today(), key="treasury_from"
        )
        _show_schwab_purchase_review(st, lots)
        posted_through = _show_cash_reconciliation(st, lots, sales)
        events = project_receipts(lots, from_date=from_date, sales=sales)
        if posted_through is not None:
            events = tuple(event for event in events if event.day > posted_through)
        st.caption(
            "Projected contractual cash if held to maturity. Confirm dates and "
            "amounts against posted broker transactions. IRA receipts stay in the IRA."
        )
        st.table(
            [
                {
                    "Account": lot.account,
                    "CUSIP": lot.cusip,
                    "Maturity": lot.maturity,
                    "Original face value": money(lot.face),
                    "Clean cost": money(lot.clean_cost),
                    "Accrued paid": money(lot.accrued_paid),
                    "Fees": money(lot.fees),
                    "Settlement cost": money(lot.settlement_cost),
                }
                for lot in lots
            ]
        )
        if not events:
            st.info("No projected receipts from the selected date.")
            return
        monthly = defaultdict(lambda: [Decimal(0), Decimal(0)])
        for event in events:
            month = event.day.strftime("%Y-%m")
            totals = monthly[month, event.account]
            totals[0] += event.principal
            totals[1] += event.coupon
        st.table(
            [
                {
                    "Month": month,
                    "Account": account,
                    "Principal": money(principal),
                    "Coupon": money(coupon),
                    "Total cash": money(principal + coupon),
                }
                for (month, account), (principal, coupon) in sorted(monthly.items())
            ]
        )
        if len({lot.account for lot in lots}) > 1:
            combined = defaultdict(lambda: [Decimal(0), Decimal(0)])
            for (month, _), (principal, coupon) in monthly.items():
                combined[month][0] += principal
                combined[month][1] += coupon
            st.caption("All uploaded accounts by month")
            st.table(
                [
                    {
                        "Month": month,
                        "Principal": money(principal),
                        "Coupon": money(coupon),
                        "Total cash": money(principal + coupon),
                    }
                    for month, (principal, coupon) in sorted(combined.items())
                ]
            )
        principal = sum(event.principal for event in events)
        coupon = sum(event.coupon for event in events)
        st.metric("Total projected cash", money(principal + coupon))
        with st.expander("Payment dates by CUSIP"):
            st.table(
                [
                    {
                        "Date": event.day,
                        "Account": event.account,
                        "CUSIP": event.cusip,
                        "Principal": money(event.principal),
                        "Coupon": money(event.coupon),
                        "Total cash": money(event.total),
                    }
                    for event in events
                ]
            )


def _show_schwab_purchase_review(st, lots):
    with st.expander("Check purchase debits from Schwab Transactions"):
        st.caption(
            "Choose the account that supplied each export. Schwab provides trade "
            "dates and debits in this file. Settlement dates come from the purchase "
            "lots. This comparison does not verify cash posting dates."
        )
        for account in sorted({lot.account for lot in lots}):
            upload = st.file_uploader(
                f"Schwab Transactions CSV · {account}",
                type=["csv"],
                key=f"treasury_schwab:{account}",
            )
            if upload is None:
                continue
            account_lots = tuple(lot for lot in lots if lot.account == account)
            try:
                debits = read_treasury_purchase_debits(
                    upload.getvalue().decode("utf-8-sig"), account, account_lots
                )
                checks = reconcile_receipts(
                    (),
                    debits,
                    lots=account_lots,
                    from_date=min(lot.settlement_date for lot in account_lots),
                    through_date=max(lot.settlement_date for lot in account_lots),
                )
            except (UnicodeError, ValueError) as error:
                st.error(str(error))
                continue
            st.table(
                [
                    {
                        "Settlement date": item.due_date,
                        "CUSIP": item.cusip,
                        "Expected debit": money(item.expected),
                        "Export debit": money(item.posted),
                        "Status": item.status,
                    }
                    for item in checks
                ]
            )


def _show_cash_reconciliation(st, lots, sales):
    st.download_button(
        "Download posted cash template",
        ",".join(CASH_COLUMNS) + "\n",
        "treasury-posted-cash.csv",
        "text/csv",
        key="treasury_cash_template",
    )
    upload = st.file_uploader(
        "Posted Treasury purchases, sales, principal, and coupons",
        type=["csv"],
        key="treasury_cash",
    )
    if upload is None:
        return None
    st.caption(
        "Use the settlement date for purchases and sales and the scheduled payment "
        "date for principal and coupons in due_date. "
        "Use Schwab’s posting date in posted_date. "
        "Enter purchase debits as negative amounts including accrued interest "
        "and fees. Enter sales as positive net proceeds. "
        "The review compares both sources through the selected "
        "date. The forward ladder starts after that date."
    )
    start = st.date_input(
        "Reconcile from",
        min(lot.settlement_date for lot in lots),
        key="treasury_cash_start",
    )
    through = st.date_input(
        "Reconcile through",
        date.today(),
        key="treasury_cash_end",
    )
    try:
        posted = read_posted_cash(upload.getvalue().decode("utf-8-sig"))
        checks = reconcile_receipts(
            project_receipts(lots, sales=sales),
            posted,
            from_date=start,
            through_date=through,
            lots=lots,
            sales=sales,
        )
    except (UnicodeError, ValueError) as error:
        st.error(str(error))
        return None
    if checks:
        st.table(
            [
                {
                    "Due date": item.due_date,
                    "Account": item.account,
                    "CUSIP": item.cusip,
                    "Type": item.kind.title(),
                    "Expected": money(item.expected),
                    "Posted": money(item.posted),
                    "Status": item.status,
                }
                for item in checks
            ]
        )
    else:
        st.info("No expected or posted cash in the reconciliation period.")
    return through

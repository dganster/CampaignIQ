"""Treasury cash-flow preview in the Positions dashboard."""

from collections import defaultdict
from datetime import date
from decimal import Decimal

from campaigniq.treasury_ladder import (
    COLUMNS,
    project_receipts,
    read_open_treasury_lots,
)
from campaigniq.ui.income_performance import money


def show_treasury_ladder(st):
    with st.expander("Treasury maturity and coupon ladder"):
        st.caption(
            "Upload a CSV of fully open Treasury bill and fixed-rate note lots. "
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
            "Open Treasury lots", type=["csv"], key="treasury_lots"
        )
        if upload is None:
            return
        try:
            lots = read_open_treasury_lots(upload.getvalue().decode("utf-8-sig"))
        except (UnicodeError, ValueError) as error:
            st.error(str(error))
            return

        from_date = st.date_input(
            "Show cash receipts from", date.today(), key="treasury_from"
        )
        events = project_receipts(lots, from_date=from_date)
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
                    "Face value": money(lot.face),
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

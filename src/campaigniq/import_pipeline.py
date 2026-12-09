"""Orchestrate broker imports into the CampaignIQ economic pipeline."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from campaigniq.campaign_reconstructor import CampaignReconstructor
from campaigniq.domain.campaign import Campaign
from campaigniq.domain.campaign_identity import scope_import_campaigns, scope_legacy_opening_lots
from campaigniq.domain.boundary_reconstruction import (
    BoundaryReconstruction,
    BoundaryReconstructionAnalyzer,
)
from campaigniq.domain.lot_book import LotBook
from campaigniq.domain.lot_book_period_applier import LotBookPeriodApplier
from campaigniq.domain.historical_lot_reconstructor import (
    HistoricalLotReconstructor,
)
from campaigniq.domain.position_event import PositionEvent
from campaigniq.domain.position_event_reconciler import (
    PositionEventReconciler,
)
from campaigniq.domain.position_history import PositionHistory
from campaigniq.domain.position_lifecycle_transition import (
    PositionLifecycleTransition,
)
from campaigniq.domain.trade import Trade
from campaigniq.domain.realized_gain_loss import RealizedGainLossRecord
from campaigniq.importers.schwab.option_assignment_flow import (
    read_option_assignment_events,
)
from campaigniq.importers.schwab.position_snapshot import to_lots
from campaigniq.domain.forex_settlement_attribution import (
    ForexSettlementAttribution,
    attribute_forex_settlements,
)
from campaigniq.importers.schwab.forex_transaction_reader import (
    SchwabForexTransactionReport,
    read_forex_transaction_report,
)
from campaigniq.importers.schwab.realized_gain_loss_reader import (
    read_realized_gain_loss_section,
)
from campaigniq.importers.schwab.position_snapshot_reader import (
    read_position_snapshot_section,
)
from campaigniq.importers.thinkorswim.trade_history_reader import (
    ThinkorswimTradeHistoryReader,
)
from campaigniq.importers.thinkorswim.trade_reader import (
    ThinkorswimTradeReader,
)
from campaigniq.importers.thinkorswim.cash_balance_reader import (
    ThinkorswimCashBalanceReader,
)
from campaigniq.importers.thinkorswim.expiration_event_reader import (
    ThinkorswimExpirationEventReader,
)
from campaigniq.importers.thinkorswim.translator import to_trade
from campaigniq.importers.thinkorswim.crypto_reader import read_crypto_report
from campaigniq.sources.thinkorswim.source_reader import ThinkorswimSourceReader


from campaigniq.importers.schwab.monthly_transaction_evidence import recover_statement_allocations, carry_assignment_deliveries
from campaigniq.domain.value_objects.forex_pair import ForexPair

from campaigniq.importers.thinkorswim.historical_forex_position_reader import (
    ThinkorswimHistoricalForexPositionReader,
)

@dataclass(frozen=True, slots=True)
class PeriodImportResult:
    """Results produced by one period import."""

    trades: tuple[Trade, ...]
    campaigns: tuple
    position_events: tuple[PositionEvent, ...]
    attribution_events: tuple[PositionEvent, ...]
    position_history: PositionHistory
    opening_lot_book: LotBook
    ending_lot_book: LotBook
    boundary_reconstruction: BoundaryReconstruction
    realized_gain_loss: tuple[RealizedGainLossRecord, ...]
    lifecycle_transitions: tuple[PositionLifecycleTransition, ...] = ()
    forex_transaction_report: SchwabForexTransactionReport | None = None
    forex_settlement_attributions: tuple[ForexSettlementAttribution, ...] = ()
    crypto_report: dict | None = None
    campaign_identity_links: tuple = ()
    observed_fifo_boundary_cases: tuple = ()


class PeriodImportPipeline:
    """Translate supported broker files into the CampaignIQ domain pipeline."""

    @staticmethod
    def _namespace_forex_campaigns(
        campaigns: tuple[Campaign, ...],
    ) -> tuple[Campaign, ...]:
        """Give FOREX campaigns IDs independent of non-FOREX campaign counts."""
        return tuple(
            Campaign(
                campaign_id=f"FX-CAMP-{index:06d}",
                trades=campaign.trades,
                started_before_data=campaign.started_before_data,
            )
            for index, campaign in enumerate(campaigns, start=1)
        )

    def __init__(self) -> None:
        self._source_reader = ThinkorswimSourceReader()
        self._historical_forex_position_reader = (
            ThinkorswimHistoricalForexPositionReader(
                self._source_reader,
            )
        )
        self._trade_history_reader = ThinkorswimTradeHistoryReader()
        self._trade_reader = ThinkorswimTradeReader(
            self._source_reader,
            self._trade_history_reader,
        )
        self._cash_balance_reader = ThinkorswimCashBalanceReader()
        self._expiration_event_reader = ThinkorswimExpirationEventReader(
            self._cash_balance_reader,
        )
        self._position_event_reconciler = PositionEventReconciler()
        self._campaign_reconstructor = CampaignReconstructor()
        self._historical_lot_reconstructor = HistoricalLotReconstructor(
            campaign_reconstructor=self._campaign_reconstructor,
        )
        self._boundary_analyzer = BoundaryReconstructionAnalyzer()
        self._lot_book_period_applier = LotBookPeriodApplier()

    def run(
        self,
        *,
        period_start: date,
        period_end: date,
        thinkorswim_trade_history: str | Path,
        opening_snapshot: str | Path | None = None,
        opening_snapshot_at: datetime | None = None,
        carried_opening_lot_book: LotBook | None = None,
        assignment_lines: tuple[list[str], ...] = (),
        expiration_lines: tuple[list[str], ...] = (),
        boundary_assignment_lines: tuple[list[str], ...] = (),
        realized_gain_loss_report: str | Path | None = None,
        forex_transaction_report: str | Path | None = None,
        historical_trade_histories: tuple[str | Path, ...] = (),
        historical_period_start: date | None = None,
        historical_source_root: str | Path | None = None,
        campaign_namespace: str | None = None,
        previously_applied_deliveries: tuple[PositionEvent, ...] = (),
        preserve_carried_state: bool = False,
        opening_origin_evidence=None,
    ) -> PeriodImportResult:
        """Run one monthly import from source records through boundary analysis."""

        if type(preserve_carried_state) is not bool:
            raise ValueError("preserve_carried_state must be a boolean.")
        if opening_origin_evidence is not None and not preserve_carried_state:
            raise ValueError('Opening origin evidence requires carried-state preview mode.')
        if preserve_carried_state:
            if (carried_opening_lot_book is None or opening_snapshot is not None
                    or opening_snapshot_at is not None):
                raise ValueError("Continuity mode requires exactly one carried opening state.")
            if historical_trade_histories or historical_source_root is not None or historical_period_start is not None:
                raise ValueError("Continuity mode cannot reconstruct or reseed historical opening state.")
            if (period_start.day != 1 or (period_end + date.resolution).day != 1
                    or (period_start.year, period_start.month) != (period_end.year, period_end.month)
                    or campaign_namespace != f"{period_start:%Y-%m}"):
                raise ValueError("Continuity mode requires a complete month and its exact namespace.")
            # Developer replay only: standard monthly execution never enables it.
            from campaigniq.historical_backfill_replay import _book
            from campaigniq.persistence.lot_book_store import serialize_lot_book
            _book(serialize_lot_book(period_end=period_start - date.resolution,
                lot_book=carried_opening_lot_book), period_start - date.resolution)
            return self._run_once(
                campaign_namespace=campaign_namespace,
                previously_applied_deliveries=previously_applied_deliveries,
                period_start=period_start, period_end=period_end,
                thinkorswim_trade_history=thinkorswim_trade_history,
                opening_snapshot=None, opening_snapshot_at=None,
                carried_opening_lot_book=carried_opening_lot_book,
                assignment_lines=assignment_lines, expiration_lines=expiration_lines,
                boundary_assignment_lines=boundary_assignment_lines,
                realized_gain_loss_report=realized_gain_loss_report,
                forex_transaction_report=forex_transaction_report,
                historical_trade_histories=(), historical_period_start=None,
                seed_historical=False, preserve_carried_state=True, opening_origin_evidence=opening_origin_evidence)

        # Preserve the existing manual-history behavior exactly.
        if historical_source_root is None:
            return self._run_once(
                campaign_namespace=campaign_namespace,
                previously_applied_deliveries=previously_applied_deliveries,
                period_start=period_start,
                period_end=period_end,
                thinkorswim_trade_history=thinkorswim_trade_history,
                opening_snapshot=opening_snapshot,
                opening_snapshot_at=opening_snapshot_at,
                carried_opening_lot_book=carried_opening_lot_book,
                assignment_lines=assignment_lines,
                expiration_lines=expiration_lines,
                boundary_assignment_lines=boundary_assignment_lines,
                realized_gain_loss_report=realized_gain_loss_report,
                forex_transaction_report=forex_transaction_report,
                historical_trade_histories=historical_trade_histories,
                historical_period_start=historical_period_start,
            )

        # First pass: deliberately do not seed historical evidence.
        first_pass = self._run_once(
            campaign_namespace=campaign_namespace,
            previously_applied_deliveries=previously_applied_deliveries,
            period_start=period_start,
            period_end=period_end,
            thinkorswim_trade_history=thinkorswim_trade_history,
            opening_snapshot=opening_snapshot,
            opening_snapshot_at=opening_snapshot_at,
            carried_opening_lot_book=carried_opening_lot_book,
            assignment_lines=assignment_lines,
            expiration_lines=expiration_lines,
            boundary_assignment_lines=boundary_assignment_lines,
            realized_gain_loss_report=realized_gain_loss_report,
            forex_transaction_report=forex_transaction_report,
            historical_trade_histories=historical_trade_histories,
            historical_period_start=historical_period_start,
            seed_historical=False,
        )

        requirements = first_pass.boundary_reconstruction.historical_requirements

        if not requirements:
            return first_pass

        from campaigniq.domain.historical_evidence import (
            ThinkorswimHistoricalEvidenceRepository,
        )
        from campaigniq.domain.historical_evidence_resolver import (
            HistoricalEvidenceResolver,
        )

        resolver = HistoricalEvidenceResolver(
            ThinkorswimHistoricalEvidenceRepository(
                historical_source_root
            )
        )

        discovered_paths: dict[Path, object] = {}

        for requirement in requirements:
            resolution = resolver.resolve(requirement)

            for evidence in resolution.trade_history:
                discovered_paths[evidence.path] = evidence

        if not discovered_paths:
            return first_pass

        all_history = tuple(
            dict.fromkeys(
                (
                    *historical_trade_histories,
                    *discovered_paths.keys(),
                )
            )
        )

        historical_starts = [
            evidence.coverage_start
            for evidence in discovered_paths.values()
        ]

        effective_historical_period_start = historical_period_start

        if historical_starts:
            discovered_start = min(historical_starts)

            if (
                effective_historical_period_start is None
                or discovered_start < effective_historical_period_start
            ):
                effective_historical_period_start = discovered_start

        return self._run_once(
            campaign_namespace=campaign_namespace,
            previously_applied_deliveries=previously_applied_deliveries,
            period_start=period_start,
            period_end=period_end,
            thinkorswim_trade_history=thinkorswim_trade_history,
            opening_snapshot=opening_snapshot,
            opening_snapshot_at=opening_snapshot_at,
            carried_opening_lot_book=carried_opening_lot_book,
            assignment_lines=assignment_lines,
            expiration_lines=expiration_lines,
            boundary_assignment_lines=boundary_assignment_lines,
            realized_gain_loss_report=realized_gain_loss_report,
            forex_transaction_report=forex_transaction_report,
            historical_trade_histories=all_history,
            historical_period_start=effective_historical_period_start,
        )

    def _read_historical_forex_positions(
        self,
        filenames: tuple[str | Path, ...],
        *,
        start: date | None,
        end: date,
    ) -> dict[str, Decimal]:
        """Build Forex positions from historical executions before the period."""

        return self._historical_forex_position_reader.read(
            filenames,
            start=start,
            end=end,
        )

    @staticmethod
    def _carried_forex_positions(book: LotBook | None) -> dict[str, Decimal]:
        if book is None:
            return {}
        return {
            instrument.symbol: sum((lot.quantity for lot in book.lots(instrument)), Decimal("0"))
            for instrument in book.instruments()
            if isinstance(instrument, ForexPair)
        }

    def _build_opening_lot_book(
        self,
        *,
        opening_snapshot: str | Path | None,
        opening_snapshot_at: datetime | None,
        carried_opening_lot_book: LotBook | None,
    ) -> LotBook:
        """Build independent opening state from exactly one source."""

        snapshot_supplied = opening_snapshot is not None
        snapshot_at_supplied = opening_snapshot_at is not None
        carried_supplied = carried_opening_lot_book is not None

        valid_snapshot_source = (
            snapshot_supplied
            and snapshot_at_supplied
            and not carried_supplied
        )
        valid_carried_source = (
            carried_supplied
            and not snapshot_supplied
            and not snapshot_at_supplied
        )

        if not (valid_snapshot_source or valid_carried_source):
            raise ValueError(
                "Provide exactly one opening state source: "
                "opening_snapshot with opening_snapshot_at, "
                "or carried_opening_lot_book."
            )

        if carried_opening_lot_book is not None:
            return carried_opening_lot_book.clone()

        assert opening_snapshot is not None
        assert opening_snapshot_at is not None

        opening_lot_book = LotBook()

        snapshot_lines = Path(opening_snapshot).read_text().splitlines()
        snapshot_rows = read_position_snapshot_section(
            snapshot_lines,
            snapshot_at=opening_snapshot_at,
        )

        for lot in to_lots(list(snapshot_rows)):
            opening_lot_book.seed(lot)

        return opening_lot_book

    def _run_once(
        self,
        *,
        period_start: date,
        period_end: date,
        thinkorswim_trade_history: str | Path,
        opening_snapshot: str | Path | None,
        opening_snapshot_at: datetime | None,
        carried_opening_lot_book: LotBook | None,
        assignment_lines: tuple[list[str], ...],
        expiration_lines: tuple[list[str], ...],
        boundary_assignment_lines: tuple[list[str], ...],
        realized_gain_loss_report: str | Path | None,
        forex_transaction_report: str | Path | None,
        historical_trade_histories: tuple[str | Path, ...],
        historical_period_start: date | None,
        seed_historical: bool = True,
        campaign_namespace: str | None = None,
        previously_applied_deliveries: tuple[PositionEvent, ...] = (),
        preserve_carried_state: bool = False,
        opening_origin_evidence=None,
    ) -> PeriodImportResult:
        """Run one complete pipeline pass."""

        forex_initial_positions = self._read_historical_forex_positions(
            historical_trade_histories,
            start=historical_period_start,
            end=period_start - date.resolution,
        )

        if preserve_carried_state:
            assert carried_opening_lot_book is not None
            forex_initial_positions = {
                instrument.symbol: sum((lot.quantity for lot in carried_opening_lot_book.lots(instrument)), Decimal("0"))
                for instrument in carried_opening_lot_book.instruments()
                if isinstance(instrument, ForexPair)
            }

        trades = tuple(
            self._read_trades(
                thinkorswim_trade_history,
                start=period_start,
                end=period_end,
                forex_initial_positions=(forex_initial_positions |
                    self._carried_forex_positions(carried_opening_lot_book)),
            )
        )

        from campaigniq.importers.schwab.pre_split_contract_evidence import corroborate_pre_split_contracts
        trades = corroborate_pre_split_contracts(
            trades, (*assignment_lines, *expiration_lines),
            start=period_start, end=period_end,
        )

        from campaigniq.importers.schwab.cost_dividend_evidence import (
            corroborate_cost_dividend,
        )
        trades, cost_dividend = corroborate_cost_dividend(
            trades, (*assignment_lines, *expiration_lines),
            start=period_start, end=period_end,
        )

        supplemental = tuple(
            trade for lines in assignment_lines
            for trade in recover_statement_allocations(
                thinkorswim_trade_history, lines, trades,
                start=period_start, end=period_end,
            )
        )
        # Repeated copies of one statement must not duplicate a recovered trade.
        trades = tuple(sorted(
            (*trades, *dict.fromkeys(supplemental)),
            key=lambda trade: min(e.executed_at for leg in trade.legs for e in leg.executions),
        ))

        non_forex_trades = [
            trade
            for trade in trades
            if not isinstance(trade.legs[0].instrument, ForexPair)
        ]
        forex_trades = [
            trade
            for trade in trades
            if isinstance(trade.legs[0].instrument, ForexPair)
        ]

        non_forex_campaigns = tuple(
            self._campaign_reconstructor.reconstruct(non_forex_trades)
        )
        raw_forex_campaigns = tuple(
            self._campaign_reconstructor.reconstruct(forex_trades)
        )
        forex_campaigns = self._namespace_forex_campaigns(
            raw_forex_campaigns
        )
        if campaign_namespace is not None:
            non_forex_campaigns = scope_import_campaigns(non_forex_campaigns, campaign_namespace)
            forex_campaigns = scope_import_campaigns(forex_campaigns, campaign_namespace)
        campaigns = (*non_forex_campaigns, *forex_campaigns)

        assignment_events = tuple(
            event
            for lines in assignment_lines
            for event in read_option_assignment_events(lines)
            if period_start <= event.occurred_at.date() <= period_end
        )

        boundary_assignment_date = period_end + date.resolution
        while boundary_assignment_date.weekday() >= 5:
            boundary_assignment_date += date.resolution

        boundary_assignment_events = tuple(
            event
            for lines in boundary_assignment_lines
            for event in read_option_assignment_events(lines)
            if event.occurred_at.date() == boundary_assignment_date
        )

        assignment_evidence = (
            *assignment_events,
            *boundary_assignment_events,
        )

        expiration_events = self._read_expiration_events(
            thinkorswim_trade_history,
            start=period_start,
            end=period_end,
        )

        from campaigniq.importers.schwab.option_expiration_reader import read_option_expiration_events
        schwab_expirations = tuple(dict.fromkeys(
            event for lines in expiration_lines
            for event in read_option_expiration_events(lines, start=period_start, end=period_end)
        ))
        # Thinkorswim EXP cash-balance records represent stock deliveries;
        # Schwab expiration records represent option-contract offsets.
        # Do not apply the same contract/quantity/date twice.
        existing = {
            (change.instrument, change.quantity, event.occurred_at.date())
            for event in expiration_events for change in event.changes
        }
        schwab_expirations = tuple(
            event for event in schwab_expirations
            if not all((change.instrument, change.quantity, event.occurred_at.date()) in existing
                       for change in event.changes)
        )

        original_position_events = self._position_event_reconciler.reconcile(
            (*assignment_events, *expiration_events, *schwab_expirations),
            corroborating_assignments=boundary_assignment_events,
        )
        position_events = self._position_event_reconciler.reconcile(
            (*carry_assignment_deliveries(
                assignment_events, previously_applied_deliveries,
                period_start=period_start,
            ), *expiration_events, *schwab_expirations),
            corroborating_assignments=boundary_assignment_events,
        )

        attribution_events = (
            *original_position_events,
            *boundary_assignment_events,
        )

        position_history = PositionHistory()

        for trade in trades:
            position_history.add_trade(trade)

        for event in position_events:
            position_history.add_event(event)

        realized_gain_loss = (
            read_realized_gain_loss_section(
                Path(realized_gain_loss_report).read_text().splitlines()
            )
            if realized_gain_loss_report is not None
            else ()
        )

        opening_lot_book = self._build_opening_lot_book(
            opening_snapshot=opening_snapshot,
            opening_snapshot_at=opening_snapshot_at,
            carried_opening_lot_book=carried_opening_lot_book,
        )

        if cost_dividend is not None:
            adjustment = cost_dividend.adjustment(
                opening_lot_book, trades, position_events,
            )
            position_events = (*position_events, adjustment)
            attribution_events = (*attribution_events, adjustment)
            position_history.add_event(adjustment)
            realized_gain_loss = cost_dividend.corroborate_realized(realized_gain_loss)

        from campaigniq.importers.schwab.option_split_reader import read_option_split_events
        split_events = tuple(dict.fromkeys(
            event for lines in expiration_lines
            for event in read_option_split_events(lines, opening_lot_book=opening_lot_book,
                trades=trades, start=period_start, end=period_end)
        ))
        position_events = tuple(sorted((*position_events, *split_events), key=lambda e: e.occurred_at))
        attribution_events = tuple(sorted((*attribution_events, *split_events), key=lambda e: e.occurred_at))
        for event in split_events:
            position_history.add_event(event)

        if seed_historical:
            historical_trades = tuple(
                trade
                for filename in historical_trade_histories
                for trade in self._read_trades(
                    filename,
                    start=historical_period_start,
                    end=period_start - date.resolution,
                )
            )

            if (
                opening_snapshot is not None
                and opening_snapshot_at is not None
                and opening_snapshot_at.date() < period_start
            ):
                opening_lot_book = (
                    self._historical_lot_reconstructor
                    .advance_snapshot_through_historical_trades(
                        opening_lot_book,
                        historical_trades,
                        snapshot_at=opening_snapshot_at,
                    )
                )

            historical_expiration_events = (
                [
                    event
                    for filename in historical_trade_histories
                    for event in self._read_expiration_events(
                        filename,
                        start=historical_period_start,
                        end=period_start - date.resolution,
                    )
                ]
                if historical_period_start is not None
                else []
            )

            self._historical_lot_reconstructor.seed_missing_option_lots(
                opening_lot_book,
                historical_trades,
                historical_expiration_events=historical_expiration_events,
            )

            self._historical_lot_reconstructor.assign_assignment_option_provenance(
                opening_lot_book,
                assignment_evidence,
                historical_trades,
)

            self._historical_lot_reconstructor.seed_missing_expiration_lots(
                opening_lot_book,
                historical_expiration_events,
                campaigns,
            )

            self._historical_lot_reconstructor.seed_missing_covered_equity_lots(
                opening_lot_book,
                campaigns,
                historical_trades,
            )

            self._historical_lot_reconstructor.assign_rolled_covered_equity_provenance(
                opening_lot_book,
                campaigns,
                historical_trades,
            )

            self._historical_lot_reconstructor.assign_boundary_assignment_covered_equity_provenance(
                opening_lot_book,
                boundary_assignment_events,
                historical_trades,
            )

            self._historical_lot_reconstructor.seed_missing_assignment_covered_equity_lots(
                opening_lot_book,
                assignment_events,
                historical_trades,
            )
        else:
            historical_trades = ()

        if campaign_namespace is not None and not preserve_carried_state:
            opening_lot_book = scope_legacy_opening_lots(opening_lot_book)

        if preserve_carried_state:
            from campaigniq.domain.campaign_continuity import plan_campaign_continuity, CampaignContinuityError
            for item in position_history.items():
                instants = [item.occurred_at]
                if item.trade is not None:
                    instants.extend(execution.executed_at for leg in item.trade.legs
                                    for execution in leg.executions)
                if any(not period_start <= instant.date() <= period_end for instant in instants):
                    raise ValueError("Continuity history contains activity outside the selected month.")
            documented = ()
            if opening_origin_evidence is not None:
                from campaigniq.historical_backfill_origin_policy import verify_opening_origins
                documented = verify_opening_origins(opening_origin_evidence, opening_lot_book,
                    period_end=period_start - date.resolution)
            plan = plan_campaign_continuity(opening_lot_book=opening_lot_book,
                position_history=position_history, campaigns=campaigns,
                **({'documented_opening_lots': documented, 'link_assignment_calls': True} if opening_origin_evidence is not None else {}))
            if plan.blocking_findings:
                raise CampaignContinuityError(plan)
            campaigns = plan.campaigns
            # Preserve the existing boundary diagnostics, but run their legacy
            # provenance assignments on a disposable clone. A successful ID
            # plan must never erase unrelated historical-evidence findings.
            boundary = self._boundary_analyzer.analyze(
                period_start=period_start, campaigns=campaigns,
                opening_lot_book=opening_lot_book.clone(),
                historical_trades=(), historical_period_start=None)
        else:
            boundary = self._boundary_analyzer.analyze(
                period_start=period_start,
                campaigns=campaigns,
                opening_lot_book=opening_lot_book,
                historical_trades=historical_trades,
                historical_period_start=historical_period_start,
            )

            for campaign in campaigns:
                if not campaign.started_before_data:
                    opening_lot_book.resolve_boundary_campaign(campaign)

        (
            ending_lot_book,
            lifecycle_transitions,
        ) = self._lot_book_period_applier.apply_with_lifecycle(
            opening_lot_book=opening_lot_book,
            position_history=position_history,
            campaigns=campaigns,
        )

        if preserve_carried_state:
            from campaigniq.persistence.lot_book_store import serialize_lot_book
            previous_end = period_start - date.resolution
            assert carried_opening_lot_book is not None
            if serialize_lot_book(period_end=previous_end, lot_book=opening_lot_book) != serialize_lot_book(
                    period_end=previous_end, lot_book=carried_opening_lot_book):
                raise RuntimeError("Continuity replay changed the carried opening state.")

        parsed_forex_report = (
            read_forex_transaction_report(forex_transaction_report)
            if forex_transaction_report is not None
            else None
        )
        forex_settlement_attributions = (
            attribute_forex_settlements(
                campaigns,
                parsed_forex_report.settlements,
            )
            if parsed_forex_report is not None
            else ()
        )

        return PeriodImportResult(
            trades=trades,
            campaigns=campaigns,
            position_events=position_events,
            attribution_events=attribution_events,
            position_history=position_history,
            opening_lot_book=opening_lot_book,
            ending_lot_book=ending_lot_book,
            boundary_reconstruction=boundary,
            realized_gain_loss=realized_gain_loss,
            lifecycle_transitions=lifecycle_transitions,
            forex_transaction_report=parsed_forex_report,
            forex_settlement_attributions=forex_settlement_attributions,
            crypto_report=read_crypto_report(
                thinkorswim_trade_history, period_start=period_start, period_end=period_end,
            ),
            campaign_identity_links=plan.trade_bindings if preserve_carried_state else (),
            observed_fifo_boundary_cases=tuple(sorted({campaign.campaign_id for campaign in campaigns
                if all(link.supported_by_fifo for link in plan.trade_bindings if link.target_campaign_id == campaign.campaign_id)}))
                if preserve_carried_state and opening_origin_evidence is not None else (),
        )

    def _read_expiration_events(
        self,
        filename: str | Path,
        *,
        start: date,
        end: date,
    ) -> list[PositionEvent]:
        """Read TOS EXP Cash Balance records within a date range."""

        statement = self._source_reader.read(str(filename))

        return self._expiration_event_reader.read(
            statement.section("Cash Balance"),
            start=start,
            end=end,
        )

    def _read_trades(
        self,
        filename: str | Path,
        *,
        start: date | None,
        end: date | None,
        forex_initial_positions: dict[str, Decimal] | None = None,
    ) -> list[Trade]:
        """Read domain trades within an optional date range."""

        return self._trade_reader.read(
            filename,
            start=start,
            end=end,
            forex_initial_positions=forex_initial_positions,
        )

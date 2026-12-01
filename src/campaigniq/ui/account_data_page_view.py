"""Task-first Data navigation over existing authorized, read-only month listings."""
from datetime import date
from decimal import Decimal
import re

from campaigniq.ui.income_performance import money


def month_label(period):
    return date.fromisoformat(period + '-01').strftime('%B %Y')


def published_choices(page):
    """Merge old and new publications; prefer the receipt-verified new reader."""
    choices = {period: None for period in page.get('retained_months', ())}
    for draft in page['drafts']:
        if page['publication_statuses'][str(draft.id)]:
            period = f'{draft.year:04d}-{draft.month:02d}'
            if choices.get(period) is not None:
                raise ValueError('Multiple published workspaces for one month')
            choices[period] = draft
    return choices


def document_checklist(saved_roles, markets, *, no_trading=False):
    from campaigniq.account_draft_recovery import label
    roles = ['schwab_brokerage_statement']
    if not no_trading:
        roles += ['thinkorswim_trade_history']
        if 'Equities and options' in markets:
            roles += ['schwab_realized_gain_loss']
        if 'Forex' in markets:
            roles += ['schwab_forex_transaction_report', 'schwab_forex_monthly_statement']
        if 'Futures' in markets:
            roles += ['futures_monthly_statement_pdf_v1']
        if 'Crypto' in markets:
            from campaigniq.account_crypto_statement_sources import PREVIOUS, CURRENT
            roles += [PREVIOUS, CURRENT]
    readable={'crypto_previous_statement_pdf_v1':'Previous crypto statement','schwab_crypto_statement':'Current crypto statement'}
    return [{'Report':readable.get(role,label(role)), 'Upload status':'Saved' if role in saved_roles else 'Not saved',
             'Purpose':'Statement or daily-source alternative; see Forex source review' if role=='schwab_forex_monthly_statement' else
                       'When there are realized securities closes' if role=='schwab_realized_gain_loss' else
                       'Review with your selected monthly sources'} for role in roles]


def position_rows(positions):
    """Make signed saved holdings readable without changing their quantities."""
    rows = []
    for name, quantity in positions:
        amount = Decimal(quantity)
        if not amount.is_finite():
            raise ValueError('Invalid position quantity')
        match = re.fullmatch(r'(.+) (\d{4}-\d{2}-\d{2}) (PUT|CALL) (\S+)', name)
        instrument = name
        if match:
            symbol, expiration, kind, strike = match.groups()
            instrument = f'{symbol} {date.fromisoformat(expiration):%b %d, %Y} ${Decimal(strike):,g} {kind.title()}'
        units = 'Contracts' if match else ('Currency units' if re.fullmatch(r'[A-Z]{3}/[A-Z]{3}', name) else 'Shares / units')
        rows.append({'Instrument': instrument, 'Quantity': f'{abs(amount):,g}',
                     'Units': units, 'Long/Short': 'Short' if amount < 0 else 'Long' if amount > 0 else 'Flat'})
    return rows


def open_report(st, view, period):
    from campaigniq.ui.analytics_navigation import publish_route
    st.session_state['campaigniq_primary_view'] = view
    st.session_state['campaigniq_range_start'] = period
    st.session_state['campaigniq_range_end'] = period
    st.session_state['campaigniq_range_year'] = period[:4]
    st.session_state['campaigniq_campaign_month'] = period
    st.session_state['campaigniq_campaign_symbol'] = 'All symbols'
    st.session_state['campaigniq_campaign_result'] = 'All results'
    st.session_state['campaigniq_campaign_detail'] = None
    publish_route(st)


def render(st, service, user, account_id, *, account, page_data):
    """Route presentation only. Mutating actions stay in their guarded services."""
    from campaigniq.ui.account_signedin_inputs_view import render as inputs, render_account_settings
    try:
        key = 'signedin-input:' + service.store.registry_id + ':' + page_data['overview'].user_id + ':' + account_id
        section = st.radio('Data task', ('Prepare a month', 'Published months', 'Settings and troubleshooting'),
                           key=key+':data-task', horizontal=True)
        if section == 'Prepare a month':
            st.caption('Add your monthly reports, review the checks, then publish when the month is complete.')
            # A previously viewed published month must not hide unfinished work.
            unfinished = {str(d.id):d for d in page_data['drafts'] if not page_data['publication_statuses'][str(d.id)]}
            if unfinished and st.session_state.get(key+':draft') not in unfinished:
                selected = max(unfinished, key=lambda i:(unfinished[i].year, unfinished[i].month))
                st.session_state[key+':draft'] = selected
                if selected != page_data['selected']:
                    st.rerun()
            inputs(st, service.inputs, user, selected_account_id=account_id, deployment=True,
                   page_data=page_data, prepare_only=True, inline=True, show_settings=False)
        elif section == 'Published months':
            choices = published_choices(page_data)
            if not choices:
                st.info('No published months yet. Use Prepare a month to add your first reports.')
                return
            st.caption('All completed months for this account. Saved documents and results are read-only.')
            selected = st.selectbox('Published month', sorted(choices, reverse=True),
                                    format_func=month_label, key=key+':published-month')
            draft = choices[selected]
            # Read both results and originals before displaying any partial report.
            if draft is None:
                year, month = map(int, selected.split('-'))
                result = service.legacy.published_results(user, account_id, year, month)
                inventory = None
            else:
                result = service.inputs.results(user, account_id, draft.id, draft.revision)
                inventory = service.inputs.saved_documents(user, account_id, draft.id, draft.revision)
            if result.month != selected:
                raise ValueError('Result month differs from selection')
            render_published(st, result, selected, inventory=inventory, modern=draft is not None, key=key)
        else:
            st.caption('Occasional account setup and saved-data checks. These are not required each month.')
            overview = page_data['overview']
            selected_account = next(a for a in overview.accounts if a.id == account_id)
            if selected_account.suffixes:
                st.caption('Linked broker accounts: ' + '; '.join(kind.capitalize()+' ending '+suffix for kind,suffix in selected_account.suffixes))
            render_account_settings(st, service.inputs, user, selected_account, overview, key=key)
            if account.legacy:
                if st.button('Check saved-data integrity', key=key+':integrity'):
                    result = service.legacy.inventory(user, account_id)
                    st.success('Saved-data integrity check passed.')
                    st.caption('Saved document checksums and storage reads match. This does not review or reconcile a reporting month.')
                    with st.expander('Technical check details'):
                        st.table([{'Saved result files':result.artifact_count, 'Stored import workspaces':result.active_drafts,
                                   'Uploaded document versions':result.document_versions}])
                        st.caption('Workspace counts include internal import records and do not indicate how many months are unfinished. Document versions include replaced uploads.')
            else:
                st.caption('Saved documents are verified when published results are opened.')
    except PermissionError:
        st.error('Your access to this account has changed. Reload the account list.')
    except Exception:
        st.error('Saved month information could not be verified. Reload before retrying; no data was changed.')


def render_published(st, result, period, *, inventory, modern, key):
    st.subheader(month_label(period) + ' · Published')
    st.caption('This month is complete and read-only. Viewing it does not rerun imports or change saved results.')
    st.subheader('Source documents')
    if inventory is None:
        st.info('This month was imported with older history. A document-by-document list is not available in this view; this does not establish that the originals are missing.')
    else:
        from campaigniq.account_draft_recovery import AUDIT_PREFIX, CONFIRMATIONS
        rows = [r for r in inventory['documents'] if not r['superseded'] and not r['role'].startswith(AUDIT_PREFIX) and r['role'] not in CONFIRMATIONS]
        if rows:
            st.table([{'Document':r['purpose'], 'Filename':r['filename'], 'Status':'Saved'} for r in rows])
        else:
            st.caption('No source-document listing is available for this month.')
        with st.expander('Upload history and confirmations'):
            st.table([{'Document':r['purpose'], 'Filename':r['filename'], 'Status':'Replaced' if r['superseded'] else 'Saved'} for r in inventory['documents']])
    if modern and getattr(result,'no_trading_month',False):
        st.caption('No trading activity was confirmed for this month. Opening positions and campaign identities were carried forward.')
    st.subheader('Monthly results')
    st.write('Broker-reported realized P&L: ' + money(Decimal(result.brokerage_realized_usd)))
    st.caption('Securities broker realized closes only. Forex, futures, income and unrealized changes are separate.')
    fx = getattr(result, 'forex_settled_usd', None)
    if fx is not None and (not modern or result.forex_applicable):
        st.write('Forex settled P&L: ' + money(Decimal(fx)))
        st.caption('Settlement results exclude financing and other cash activity.')
    if modern and getattr(result, 'futures_applicable', False):
        st.write('Futures/options net realized P&L: ' + money(Decimal(result.futures_realized_usd)))
        st.caption(result.futures_evidence_status)
    if modern:
        income_evidence = getattr(result, 'income_evidence', None)
        if income_evidence is not None and income_evidence.status == 'verified' and income_evidence.income is not None:
            income = income_evidence.income
            st.table([{'Statement cash activity':label, 'Amount':money(amount)} for label,amount in (
                ('Dividends',income.dividends), ('Interest credited',income.credited_interest),
                ('Interest expense',income.interest_expense), ('Other expenses / withholding',income.other_expense))])
            st.caption('Statement cash activity is separate from trading results; unrealized changes are excluded.')
        from campaigniq.ui.income_performance import show_statement
        # Preserve income coverage and owner-approved Forex limitations.
        with st.expander('Income, expenses and Forex details'):
            show_statement(st, getattr(result, 'income_evidence', None))
            if getattr(result, 'forex_policy_approved', False):
                st.write('Owner-approved Forex financing: ' + money(Decimal(result.forex_financing_usd)))
                st.caption('Owner-approved daily-session basis. Original CSV differences and daily coverage limits remain retained.')
                st.write('Forex cash: '+money(Decimal(result.forex_opening_cash_usd))+' → '+money(Decimal(result.forex_ending_cash_usd))+'; net change '+money(Decimal(result.forex_net_cash_change_usd)))
    else:
        st.caption('Income, expenses and futures coverage are not established by this older summary. Missing coverage is not treated as zero.')
    for warning in getattr(result, 'warnings', ()):
        st.warning(warning)
    st.subheader('Month-end positions')
    st.caption('Holdings remaining at the end of '+month_label(period)+'. Option dates are expiration dates, not transaction dates.')
    if result.positions:
        st.dataframe(position_rows(result.positions), hide_index=True)
    else:
        st.info('No open positions in the saved month-end holdings.')
    if modern and getattr(result, 'crypto_applicable', False):
        from campaigniq.ui.crypto_evidence_view import render_crypto_limitations
        render_crypto_limitations(st, status=result.crypto_status, warnings=result.crypto_warnings)
    elif not modern:
        st.caption('Crypto evidence: '+result.crypto_status)
    if result.crypto_positions:
        with st.expander('Crypto month-end holdings'):
            st.dataframe([{'Instrument':name,'Quantity':f'{Decimal(q):,g}'} for name,q in result.crypto_positions], hide_index=True)
    with st.expander('Broker close records and cost basis'):
        st.dataframe([{'Close date':r[0], 'Instrument':r[1], 'Quantity closed':f'{Decimal(r[2]):,g}',
                       'Proceeds':money(Decimal(r[3])), 'Cost basis':money(Decimal(r[4])),
                       'Realized P&L':money(Decimal(r[5]))} for r in result.realized], hide_index=True)
        st.caption('These are the broker-reported close results for the selected month.')
    with st.expander('Month-end lots and cost basis'):
        st.dataframe([{'Instrument':r[0], 'Signed quantity':f'{Decimal(r[1]):,g}',
                       'Cost basis':money(Decimal(r[3] if modern else r[2])) if (r[3] if modern else r[2])!='Unknown' else 'Unknown',
                       'Basis source':r[4] if modern else r[3], 'Campaign':r[5] if modern else r[4]}
                      for r in result.lots], hide_index=True)
    if modern and result.forex_applicable:
        with st.expander('Forex settlement records'):
            st.dataframe([{'Reference':r[0], 'Instrument':r[1], 'Settled P&L':money(Decimal(r[2])), 'Campaign':r[3]}
                          for r in result.forex_settlements], hide_index=True)
    with st.expander('Technical result details'):
        st.caption('Saved results were read and verified without rerunning the import.')
        if modern:
            st.caption('Source revision: '+str(result.revision)+'; verified original documents: '+str(result.original_documents))
        else:
            st.caption('Saved result files checked: '+str(result.source_artifacts))
    st.subheader('Explore this month')
    for view in ('Overview','Campaigns','Positions'):
        st.button('Open '+view, key=key+':open:'+view, on_click=open_report, args=(st,view,period))

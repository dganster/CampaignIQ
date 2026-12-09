"""Saved inputs, reconciliation and explicit LOCAL new-account publication."""
from hashlib import sha256
from contextlib import nullcontext
from calendar import monthrange
from datetime import date, timedelta

from campaigniq.account_import_preview import UPLOAD_ROLES
from campaigniq.broker_account_binding import KINDS
from campaigniq.import_draft_bridge import RestoredUpload


def render(st, service, server_user, *, selected_account_id=None, deployment=False, page_data=None, prepare_only=False, inline=False, show_settings=True):
    if type(deployment) is not bool:raise ValueError("Explicit application view mode required")
    if deployment:
        from campaigniq.performance_monitor import TimedService
        service=TimedService(service)
    try:
        overview = page_data['overview'] if deployment and page_data is not None else service.gateway.overview(server_user)
        with nullcontext() if inline else st.expander('Monthly workspace' if deployment else 'Monthly inputs for new brokerage accounts'):
            st.caption('Save source documents, check closing inventory, and publish a reconciled month for the selected account.' if deployment else
                'Local development only. Existing workspace records are untouched. Publish locally stores a reconciled month only in the local development database.')
            if not overview.accounts:
                st.info('Add a new brokerage account in Account administration first.' if deployment else 'Add a new brokerage account in Local account administration first.')
                return
            choices = {a.id:a for a in overview.accounts}
            if selected_account_id is not None and selected_account_id not in choices:
                raise PermissionError('Selected account is unavailable')
            account_id = selected_account_id if selected_account_id is not None else st.selectbox('New brokerage account', list(choices),
                format_func=lambda key: choices[key].name + (' [archived]' if choices[key].archived else '') + ' · ' + key[:8],
                key='new-account-selection:' + overview.user_id + ':' + service.gateway._directory.registry_id)
            account = choices[account_id]
            guided=deployment and callable(getattr(service,'saved_documents',None))
            key = 'signedin-input:' + service.gateway._directory.registry_id + ':' + overview.user_id + ':' + account_id
            combined_screen=deployment and callable(getattr(service,'draft_screen',None))
            combined_display=combined_screen or (deployment and callable(getattr(service,'draft_display',None)))
            # The deployment overview above already entered the same schema- and
            # role-verified gateway. Actions still authorize in their own calls.
            if not combined_display and not service.gateway.storage_ready(server_user):
                if deployment:
                    st.error('Account storage could not be verified. Contact an administrator.')
                elif overview.administrator:
                    st.info('Initialize the separate local input tables before saving drafts.')
                    if st.button('Enable local monthly input storage', key=key + ':initialize'):
                        service.gateway.initialize(server_user)
                        st.rerun()
                else:
                    st.info('An administrator must enable local monthly input storage.')
                return
            if account.suffixes and show_settings:
                (st.caption if deployment else st.success)('Broker account bound: ' + '; '.join(kind.capitalize() + ' ending ' + suffix
                           for kind, suffix in account.suffixes))
            elif not account.suffixes:
                st.info('Set up the broker account identifier under Settings and troubleshooting before saving documents.')
            if show_settings:
                render_account_settings(st,service,server_user,account,overview,key=key,guided=guided)
            screen_data=page_data if deployment else None
            if combined_screen and screen_data is None:
                from campaigniq.account_deployment_application import DraftSelectionUnavailable
                try:
                    screen_data=service.draft_screen(server_user,account_id,preferred_draft_id=st.session_state.get(key+':draft'))
                except DraftSelectionUnavailable as error:
                    st.error(str(error))
                    if st.button('Reload saved months',key=key+':reload-drafts'):
                        st.session_state.pop(key+':draft',None)
                        st.rerun()
                    return
            drafts = {str(d.id):d for d in (screen_data['drafts'] if screen_data is not None else service.drafts(server_user, account_id))}
            from campaigniq.ui.account_month_selection import next_month, month_option
            from calendar import month_name
            displays={}
            statuses=dict(screen_data.get('publication_statuses',{})) if screen_data is not None else {}
            for identifier,item in drafts.items():
                if identifier not in statuses:
                    if screen_data is None and combined_display:
                        displays[identifier]=service.draft_display(server_user,account_id,item.id,item.revision)
                        statuses[identifier]=displays[identifier]['published']
                        continue
                    statuses[identifier]=(screen_data['display']['published'] if screen_data is not None and identifier==screen_data['selected'] else
                        service.published(server_user,account_id,item.id,item.revision))
            published_periods=set(page_data.get('retained_months',())) if page_data is not None else set()
            published_periods.update(f'{d.year:04d}-{d.month:02d}' for identifier,d in drafts.items() if statuses[identifier])
            if account.writable:
                suggested_year,suggested_month=next_month(published_periods)
                with st.expander('Start another month' if prepare_only else 'Start or resume a month', expanded=prepare_only and not any(not statuses[i] for i in drafts)):
                    st.caption('Choose a month to create a draft or resume an existing one. Published months remain read-only.')
                    with st.form(key + ':create'):
                        year = int(st.number_input('Year', min_value=1900, max_value=2200, value=suggested_year, key=key + ':year'))
                        month = st.selectbox('Month',tuple(range(1,13)),index=suggested_month-1,
                            format_func=lambda value:month_name[value],key=key + ':month-name')
                        if st.form_submit_button('Create or resume draft'):
                            # Keep the created/resumed period selected on the next
                            # fresh read; do not alter the published-history view.
                            created=service.create(server_user, account_id, year, month)
                            if created is not None and getattr(created,'id',None) is not None:
                                st.session_state[key+':draft']=str(created.id)
                            st.rerun()
            else:
                st.info('View access only. Saved documents remain readable; uploads are disabled.')
            if prepare_only:
                drafts = {i:d for i,d in drafts.items() if not statuses[i]}
            if not drafts:
                st.info(('No unfinished month. Choose a reporting month above to begin.' if account.writable else 'No unfinished months are available to view.') if prepare_only else ('No saved monthly drafts. Open Start or resume a month to choose a reporting month.' if account.writable else 'No saved monthly drafts are available to view.'))
                return
            ordered=sorted(drafts,key=lambda identifier:(drafts[identifier].year,drafts[identifier].month),reverse=True)
            if prepare_only and st.session_state.get(key+':draft') not in drafts:
                st.session_state[key+':draft']=ordered[0]
            if key+':draft' not in st.session_state and screen_data is not None and screen_data['selected'] is not None:
                st.session_state[key+':draft']=screen_data['selected']
            selected = st.selectbox('Month to prepare' if prepare_only else 'Saved month', ordered,
                format_func=lambda value: month_option(drafts[value],statuses[value]), key=key + ':draft')
            if screen_data is not None and selected!=screen_data['selected']:
                st.rerun()
            draft = drafts[selected]
            stable_key=key+':'+selected
            key=stable_key+':'+str(draft.revision)
            display=screen_data['display'] if screen_data is not None else displays.get(selected)
            published = display['published'] if display is not None else service.published(server_user, account_id, draft.id, draft.revision)
            month_label = date(draft.year, draft.month, 1).strftime('%B %Y')
            if not prepare_only:
                with st.expander('Month details'):
                    st.caption('Saved document revision ' + str(draft.revision))
                    st.caption('Reporting month: ' + f'{draft.year:04d}-{draft.month:02d}')
            if published:
                st.success('Published · ' + month_label + '. This month is published. Saved originals are preserved.' if deployment else 'This month is published locally. Saved originals are preserved.')
            else:
                if prepare_only:
                    st.subheader('Prepare ' + month_label)
                    st.caption('Your saved documents are kept while you complete this month. Published results change only after you review and explicitly publish.')
                else:
                    st.caption('Draft · ' + month_label + '. Published history is preserved.')
            guided=deployment and callable(getattr(service,'saved_documents',None))
            no_trading_path=False
            markets=('Equities and options','Forex','Futures','Crypto')
            if guided and published:
                from campaigniq.ui.account_draft_recovery_view import render as render_saved_documents
                render_saved_documents(st,service,server_user,account_id,draft,key=key,writable=False,published=True,**({'inventory':display['inventory']} if display is not None else {}))
                if st.button('View published results',key=key+':results'):
                    show_published_results(st,service,server_user,account_id,draft,deployment=deployment)
                return
            if guided:
                if st.session_state.get(stable_key+':notice'):st.success(st.session_state[stable_key+':notice'])
                st.subheader('1. Activity this month')
                mode=st.radio('Choose the monthly workflow',('I traded','No trading activity'),
                    index=1 if (display['no_trading'] if display is not None else service.no_trading_status(server_user,account_id,draft.id,draft.revision)) else (0 if published else None),
                    key=stable_key+':activity',disabled=published)
                no_trading_path=mode=='No trading activity'
                from campaigniq.ui.account_draft_recovery_view import render as render_saved_documents
                saved_roles=render_saved_documents(st,service,server_user,account_id,draft,key=key,writable=account.writable,published=published,**({'inventory':display['inventory']} if display is not None else {}))
                if mode is None:
                    st.info('Choose whether you traded in '+month_label+' to see the documents you need.')
                    return
                if not no_trading_path:
                    defaults=['Equities and options']
                    for name,token in (('Forex','forex'),('Futures','futures'),('Crypto','crypto')):
                        if any(token in r for r in saved_roles):defaults.append(name)
                    durable_markets=callable(getattr(service,'market_selection',None))
                    saved_markets=service.market_selection(server_user,account_id,draft.id,draft.revision) if durable_markets else None
                    markets=st.multiselect('Markets to include this month',markets,default=saved_markets if saved_markets is not None else defaults,key=stable_key+':markets',disabled=published or (durable_markets and not account.writable))
                    if durable_markets and account.writable and markets:
                        if st.button('Save market choices',key=key+':save-markets'):
                            service.save_market_selection(server_user,account_id,draft.id,draft.revision,markets)
                            st.session_state[stable_key+':notice']='Market choices saved for '+month_label+'.'
                            st.rerun()
                        st.caption('Save market choices to remember them when you return to this month.')
                if not no_trading_path and not markets:
                    st.info('Select at least one market to continue.');return
                st.subheader('2. Documents')
                if prepare_only:
                    from campaigniq.ui.account_data_page_view import document_checklist
                    st.table(document_checklist(saved_roles, markets, no_trading=no_trading_path))
                    st.caption('Saved means uploaded, not yet approved. Review month checks completeness, account ownership and reconciliation; extra evidence may be needed.')
                if no_trading_path:
                    st.caption('Save the monthly Brokerage Statement. Empty trading reports are not required.')
                    if saved_roles:st.caption('Use Correct this draft or start over above to remove mistaken saved uploads.')
            upload_locked=guided and 'no_trading_owner_confirmation_v1' in saved_roles
            if upload_locked:st.info('A no-trading confirmation is saved. To change the inputs, remove that confirmation using Correct this draft above; then save the updated documents and review again.')
            if account.writable and not published and not upload_locked:
                roles=tuple(r for r in UPLOAD_ROLES if r!='schwab_crypto_statement') if deployment and getattr(service,'multi_asset_enabled',False) else UPLOAD_ROLES
                if guided:roles=tuple(r for r in roles if ('forex' not in r or 'Forex' in markets) and ('crypto' not in r or 'Crypto' in markets))
                if no_trading_path:roles=('schwab_brokerage_statement',)
                from campaigniq.account_draft_recovery import label
                if guided and not no_trading_path:
                    st.markdown('#### Securities and Forex documents')
                    if 'Futures' in markets or 'Crypto' in markets:
                        st.caption('Use this document selector for securities and Forex reports. Futures and Crypto have dedicated upload sections below, still within Documents.')
                if guided and len(roles)==1:
                    role=roles[0];st.caption('Document: '+label(role))
                else:
                    role = st.selectbox('Document role', roles, index=None, format_func=label,
                        placeholder='Select a document type…', key=key + ':role')
                if role == 'schwab_forex_transaction_report':
                    start = date(draft.year, draft.month, 1) - timedelta(days=1)
                    end = date(draft.year, draft.month, monthrange(draft.year, draft.month)[1])
                    st.info(f'Forex Transaction Report: export {start:%B %d, %Y} through {end:%B %d, %Y}.')
                if role is not None:
                    st.caption(document_guidance(role,draft.year,draft.month))
                # Upload widgets must rerun immediately so Save reflects file presence.
                # Role-specific keys prevent a pending file moving to a different document type.
                with st.container():
                    upload = st.file_uploader('Broker document', type=['pdf', 'txt', 'csv'], key=key + ':file:'+str(role),disabled=role is None)
                    replace = st.checkbox('Replace the saved document; preserve its original in history', key=key+':replace:'+str(role)) if guided and role in saved_roles else (False if guided else st.checkbox('Confirm replacement of this role; preserve the previous original',key=key+':replace'))
                    associated = st.checkbox('I confirm this Gain/Loss report belongs to the selected account and month', key=key + ':associate') if deployment and role == 'schwab_realized_gain_loss' else False
                    if st.button('Save document',key=key+':save-document',disabled=role is None or upload is None):
                        if role is None:
                            st.error('Select a document type first.')
                        elif upload is None:
                            st.error('Choose a document first.')
                        else:
                            restored=RestoredUpload(upload.name, upload.type, upload.getvalue())
                            if associated:
                                if role!='schwab_realized_gain_loss':raise ValueError('Same-account confirmation applies only to the Gain/Loss report')
                                service.save_associated_gain_loss(server_user,account_id,draft.id,draft.revision,restored,
                                    confirm_same_account=True,replace=replace)
                            else:
                                service.save(server_user, account_id, draft.id, draft.revision, role,restored,replace=replace)
                            if guided:st.session_state[stable_key+':notice']='Document saved. It appears in Saved documents above.'
                            st.rerun()
            if deployment and not no_trading_path and 'Futures' in markets and hasattr(service, 'confirm_empty_futures_opening'):
                with st.expander('Futures opening positions'):
                    as_of = date(draft.year,draft.month,1) - timedelta(days=1)
                    st.caption('For accounts resuming futures trading with no carried positions. '
                        'This records your confirmation, not independent broker verification, and does not publish a month.')
                    if st.button('Check saved futures opening confirmation', key=key + ':futures-opening-status'):
                        status = service.futures_opening_status(server_user,account_id,draft.id,draft.revision)
                        if status['confirmed']:
                            st.success('No futures or futures-options positions as of ' + status['opening_as_of'] +
                                ' — confirmed by account owner; not independently broker-verified.')
                        else:
                            st.info('No saved futures opening confirmation for this month.')
                    if account.writable and not published:
                        with st.form(key + ':futures-opening'):
                            empty = st.checkbox(f'I confirm this account had no futures or futures-options positions open on {as_of:%B %d, %Y}',
                                key=key + ':empty-futures')
                            if st.form_submit_button('Save empty futures opening confirmation'):
                                service.confirm_empty_futures_opening(server_user,account_id,draft.id,draft.revision,
                                    confirm_empty_opening=empty)
                                st.rerun()
            if deployment and not no_trading_path and 'Futures' in markets and hasattr(service, 'futures_preview'):
                with st.expander('Futures documents and source checks', expanded=guided):
                    st.caption('Save the empty opening confirmation first. This separate preview does not publish a month.')
                    if account.writable and not published:
                        with st.form(key + ':futures-statement', clear_on_submit=False):
                            futures_pdf = st.file_uploader('Futures monthly statement PDF', type=['pdf'], key=key + ':futures-pdf')
                            same = st.checkbox('I confirm this futures statement belongs to the selected account and month', key=key + ':futures-association')
                            change = st.checkbox('Replace saved futures statement; preserve prior original', key=key + ':futures-replace')
                            st.caption('This records your account association. The futures GMI number is separate from securities and Forex identifiers.')
                            if st.form_submit_button('Save futures statement'):
                                if futures_pdf is None:
                                    st.error('Choose the futures statement PDF first.')
                                else:
                                    service.save_futures_statement(server_user,account_id,draft.id,draft.revision,
                                        RestoredUpload(futures_pdf.name,futures_pdf.type,futures_pdf.getvalue()),
                                        confirm_same_account=same,replace=change)
                                    st.rerun()
                    if hasattr(service, 'confirm_empty_futures_closing') and account.writable and not published:
                        end_of_month = date(draft.year,draft.month,monthrange(draft.year,draft.month)[1])
                        with st.form(key + ':futures-closing'):
                            empty_end = st.checkbox(f'I confirm this account had no futures or futures-options positions open on {end_of_month:%B %d, %Y}',
                                key=key + ':empty-ending-futures')
                            if st.form_submit_button('Save empty futures ending confirmation'):
                                service.confirm_empty_futures_closing(server_user,account_id,draft.id,draft.revision,
                                    confirm_empty_closing=empty_end)
                                st.rerun()
                    if st.button('Preview saved futures accounting', key=key + ':futures-preview'):
                        futures = service.futures_preview(server_user,account_id,draft.id,draft.revision)
                        st.write('Futures/options realized result after fees, USD: ' + futures['realized_net_usd'])
                        st.dataframe([dict(Component='Option result before fees', USD=futures['option_realized_usd']),
                            dict(Component='Underlying futures result before fees', USD=futures['futures_realized_usd']),
                            dict(Component='Fees', USD=futures['fees_cash_usd'])], hide_index=True)
                        st.caption('Opening positions and statement account association: confirmed by account owner, not independently broker-verified. '
                            'Cash sweeps are transfers and are excluded from the trading result.')
                        if futures.get('closing_positions_confirmed_by_owner'):
                            st.caption('Ending positions also confirmed empty by account owner; not independently broker-verified.')
                        else:
                            st.info('Ending positions are calculated only. Save the owner ending-position confirmation before the monthly check.')
                        st.write('Calculated ending futures positions', futures['calculated_ending_futures'])
                        st.write('Calculated ending futures-option positions', futures['calculated_ending_options'])
                        for finding in futures['blockers']:
                            st.warning(finding)
                        st.info('Read-only futures preview. No month was published.')
            if deployment and not no_trading_path and 'Crypto' in markets and getattr(service,'multi_asset_enabled',False):
                from campaigniq.ui.account_crypto_sources_view import render as render_crypto_sources
                render_crypto_sources(st,service,server_user,account_id,draft,key=key,writable=account.writable,published=published)
            if deployment and not no_trading_path and 'Forex' in markets and hasattr(service,'review_forex_cash_sources'):
                from campaigniq.ui.account_forex_cash_review_view import render as render_forex_cash
                render_forex_cash(st,service,server_user,account_id,draft,key=key,writable=account.writable,published=published)
            no_trading=False
            if guided:st.subheader('3. Review and publish')
            if deployment and (not guided or no_trading_path) and callable(getattr(service,'no_trading_preview',None)):
                from campaigniq.ui.account_no_trading_view import render as render_no_trading
                no_trading=render_no_trading(st,service,server_user,account_id,draft,key=key,writable=account.writable,published=published,guided=guided,context=overview.directory_revision if guided else None)
            forex = ('Forex' in markets and not no_trading_path) if guided else st.checkbox('Forex applicable', value=not no_trading, key=key + (':forex:no-trading' if no_trading else ':forex'))
            crypto = ('Crypto' in markets and not no_trading_path) if guided else st.checkbox('Crypto applicable', value=not no_trading, key=key + (':crypto:no-trading' if no_trading else ':crypto'))
            if deployment and not guided and not no_trading_path and not no_trading and hasattr(service, 'futures_monthly_preview'):
                with st.expander('Monthly preview including futures'):
                    st.caption('Check securities/Forex inventory, futures accounting and approved crypto sources together. No month is published by this check.' if getattr(service,'multi_asset_enabled',False) else 'Read-only securities/Forex inventory, separate futures accounting, and crypto source controls. Publication remains disabled for futures months.')
                    if st.button('Check monthly sources including futures', key=key + ':monthly-futures'):
                        monthly = service.futures_monthly_preview(server_user,account_id,draft.id,draft.revision,
                            forex_applicable=forex,crypto_applicable=crypto)
                        st.dataframe(monthly['validations'],hide_index=True)
                        st.write('Securities/Forex closing inventory reconciled:',monthly['securities_inventory_reconciled'])
                        st.write('Futures/options result after fees, USD:',monthly['futures']['realized_net_usd'])
                        if monthly.get('approved_forex_policy'):
                            st.caption('Forex uses the verified owner-approved daily-session basis. Original CSV differences and daily coverage limits remain retained.')
                        st.caption('Full original Trade History preserved. A labelled temporary projection separates already-verified futures rows for the securities checks.')
                        for finding in monthly['source_findings']:
                            st.warning(finding)
                        if monthly['inventory_mismatches']:
                            st.dataframe(monthly['inventory_mismatches'],hide_index=True)
                        if getattr(service,'multi_asset_enabled',False) and monthly['all_source_controls_ready']:
                            st.success('Monthly source and inventory checks passed. Use the separate month confirmation to publish.')
                        else:st.info(monthly['publication_blocker'])
            if not guided and not no_trading_path and st.button('Preview saved inputs', key=key + ':preview'):
                result = service.preview(server_user, account_id, draft.id, draft.revision,
                    forex_applicable=forex, crypto_applicable=crypto)
                st.dataframe([dict(Input=v.role, Valid=v.valid, Detail=v.message) for v in result.validations], hide_index=True)
                if result.inputs_ready:
                    st.success('Required input checks passed. Nothing was reconciled or published.')
                else:
                    st.info('Complete the missing or invalid inputs. No data was published.')
            if not guided and not no_trading_path and st.button('Preview closing inventory', key=key + ':reconcile'):
                result = service.reconcile(server_user, account_id, draft.id, draft.revision,
                    forex_applicable=forex, crypto_applicable=crypto)
                st.caption('Read-only quantity reconciliation. No financial approval or publication has been performed.')
                if result.inventory_reconciled:
                    st.success('Closing inventory reconciles with the supplied statement.')
                else:
                    st.warning('Closing inventory or source controls do not reconcile. Review the differences.')
                if result.closing_quantities:
                    st.dataframe([dict(Instrument=name, Quantity=quantity) for name, quantity in result.closing_quantities], hide_index=True)
                if result.mismatches:
                    st.dataframe([dict(Instrument=row.instrument, Computed=row.computed, Statement=row.statement,
                        Difference=row.difference) for row in result.mismatches], hide_index=True)
                for finding in result.source_findings:
                    st.warning(finding)
            if published and st.button('View published results',key=key+':results'):
                show_published_results(st,service,server_user,account_id,draft,deployment=deployment)
            review_ready=False
            if guided:
                from campaigniq.ui.monthly_review import render as render_review
                signature=(account_id,str(draft.id),draft.revision,overview.directory_revision,mode,tuple(sorted(markets)) if not no_trading_path else ())
                if no_trading_path:review_ready=no_trading
                else:review_ready=render_review(st,service,server_user,account_id,draft,key=key,signature=signature,forex=forex,crypto=crypto,futures='Futures' in markets,no_trading=False)
            authorization_context=sha256(repr(signature).encode()).hexdigest() if guided else str(forex)+':'+str(crypto)
            publication_enabled=getattr(service,'publication_enabled',True)
            if account.writable and not published and not publication_enabled:
                st.caption('Publication is not enabled for this application.')
            if guided and not review_ready:
                # Never retain an authorization after a failed or invalidated review.
                st.session_state.pop(key+':authorize:'+authorization_context,None)
            if account.writable and not published and publication_enabled and (not guided or review_ready):
                with st.form(key+':publication:'+authorization_context):
                    confirm = st.checkbox((f'I authorize publication for {account.name} · {month_label}' if deployment else 'I authorize publication to the local development database'),
                        key=key+':authorize:'+authorization_context)
                    st.caption('Rechecks sign-in, account, documents and closing inventory before committing. '
                               'Existing published months cannot be replaced.')
                    if guided and no_trading_path and not no_trading:st.caption('Review the statement and confirm the month above before publishing.')
                    if st.form_submit_button('Publish month' if deployment else 'Publish locally',disabled=guided and not review_ready):
                        if guided and not review_ready:raise ValueError('Review the current month before publishing')
                        if guided:st.session_state.pop(key+':monthly-review',None)
                        if guided and no_trading_path:st.session_state[key+':no-trading-publish-attempt']=True
                        service.publish(server_user, account_id, draft.id, draft.revision,
                            **({"confirm_publication":confirm} if deployment else {"authorize_local_publication":confirm}),
                            forex_applicable=forex, crypto_applicable=crypto)
                        st.rerun()
    except PermissionError:
        st.error('Current sign-in no longer has permission for this account. Reload the account list.' if deployment else 'Current sign-in no longer has permission for this account. Reload the preview.')
    except ValueError as error:
        st.error(str(error))
    except Exception:
        st.error('Account inputs could not be verified. Reload before retrying.' if deployment else 'Local inputs could not be verified. Reload before retrying.')


def render_account_settings(st,service,server_user,account,overview,*,key,guided=True):
    account_id=account.id
    if overview.administrator and not account.archived:
        with st.expander('Account settings',expanded=not bool(account.suffixes)) if guided else nullcontext():
            form_key = key + ':binding:' + str(st.session_state.get(key + ':binding-epoch', 0))
            revision_key = form_key + ':revision'
            if revision_key not in st.session_state:
                st.session_state[revision_key] = overview.directory_revision
            with st.form(form_key, clear_on_submit=True):
                kind = st.selectbox('Account identifier type', KINDS, key=form_key + ':kind')
                number = st.text_input('Full broker account identifier', autocomplete='off', key=form_key + ':number')
                confirm = st.checkbox('Confirm replacement of the existing identifier', key=form_key + ':confirm')
                st.caption('Schwab securities and Forex identifiers are separate. Only the final four digits are displayed. '
                           'Crypto statements use a separate owner source review below.')
                if st.form_submit_button('Save broker binding'):
                    service.gateway.bind(server_user, account_id, kind, number,
                        expected_revision=st.session_state[revision_key], confirm_replace=confirm)
                    st.session_state[key + ':binding-epoch'] = st.session_state.get(key + ':binding-epoch', 0) + 1
                    st.rerun()
            if st.button('Reload broker binding', key=key + ':reload-binding'):
                st.session_state[key + ':binding-epoch'] = st.session_state.get(key + ':binding-epoch', 0) + 1
                st.rerun()

def show_published_results(st,service,server_user,account_id,draft,*,deployment):
    from decimal import Decimal
    from campaigniq.ui.income_performance import money
    result = service.results(server_user, account_id, draft.id, draft.revision)
    st.subheader('Published results · ' + result.month)
    st.caption(('Saved generation • Source revision ' if deployment else 'Saved local generation • Source revision ') + str(result.revision) +
        ' • ' + str(result.original_documents) + ' original documents verified. Read-only view.')
    if getattr(result,'no_trading_month',False):
        from decimal import Decimal
        st.write('No trading activity. Published lots and campaign identities carried forward unchanged.')
        st.write('Statement cash dividends / interest: '+f'${Decimal(result.cash_income_usd):,.2f}'+' (separate from realized trading P/L)')
    st.write('Closing positions')
    if result.positions:
        st.dataframe([dict(Instrument=name, Quantity=quantity) for name, quantity in result.positions], hide_index=True)
    else:
        st.info('No open positions in the published lot state.')
    with st.expander('Closing lots and source basis'):
        st.dataframe([dict(Instrument=row[0], Quantity=row[1], Lot=row[2], Basis=money(Decimal(row[3])) if row[3]!='Unknown' else row[3],
            Source=row[4], Campaign=row[5]) for row in result.lots], hide_index=True)
    from campaigniq.ui.income_performance import money
    from decimal import Decimal
    st.write('Broker realized gain/loss: ' + money(Decimal(result.brokerage_realized_usd)))
    if result.realized:
        st.dataframe([dict(Date=row[0], Instrument=row[1], Quantity=row[2], Proceeds=money(Decimal(row[3])),
            Basis=money(Decimal(row[4])), Gain_loss=money(Decimal(row[5]))) for row in result.realized], hide_index=True)
    else:
        st.caption('No broker realized records for this month.')
    from campaigniq.ui.income_performance import show_statement
    from decimal import Decimal
    trading=Decimal(result.brokerage_realized_usd)+Decimal(result.forex_settled_usd)+Decimal(result.futures_realized_usd)
    with st.expander('Dividends, interest and performance',expanded=True):
        show_statement(st,getattr(result,'income_evidence',None),realized=trading,
            known_forex_financing=result.forex_financing_usd if result.forex_policy_approved else None)
    if result.forex_applicable:
        st.write('Forex settled P/L: ' + money(Decimal(result.forex_settled_usd)))
        st.caption('Settlement P/L only; financing and other cash activity are not included in this subtotal.')
        if getattr(result,'forex_policy_approved',False):
            st.write('Approved daily-session Forex financing: '+money(Decimal(result.forex_financing_usd)))
            st.write('Forex cash: '+money(Decimal(result.forex_opening_cash_usd))+' → '+money(Decimal(result.forex_ending_cash_usd))+
                '; net change '+money(Decimal(result.forex_net_cash_change_usd)))
            st.caption('Owner-approved daily-session basis. Original CSV differences and daily coverage limits remain retained.')
        st.dataframe([dict(Reference=row[0], Instrument=row[1], Settled_PL_USD=money(Decimal(row[2])), Campaign=row[3])
            for row in result.forex_settlements], hide_index=True)
    if getattr(result,'futures_applicable',False):
        st.write('Futures/options net realized P/L: ' + money(Decimal(result.futures_realized_usd)))
        st.caption(result.futures_evidence_status)
    if result.crypto_applicable:
        from campaigniq.ui.crypto_evidence_view import render_crypto_limitations
        render_crypto_limitations(st, status=result.crypto_status, warnings=result.crypto_warnings)
        st.dataframe([dict(Instrument=name, Quantity=quantity) for name, quantity in result.crypto_positions], hide_index=True)


def document_guidance(role,year,month):
    """Explain existing document roles without changing source requirements."""
    period=date(year,month,1)
    name=period.strftime('%B %Y')
    prior=(period-timedelta(days=1)).strftime('%B %Y')
    following=(date(year,month,monthrange(year,month)[1])+timedelta(days=1)).strftime('%B %Y')
    guidance={
        'schwab_brokerage_statement':f'Use the selected account’s {name} Brokerage Statement. It supplies month-end positions and statement activity for review.',
        'thinkorswim_trade_history':f'Use the selected account’s Trade History containing activity for {name}. Save it before reviewing a trading month.',
        'schwab_realized_gain_loss':f'Use the selected account’s Realized Gain/Loss report for {name}. It supplies broker-reported realized results; it is separate from Trade History.',
        'schwab_opening_position_snapshot':f'Use the selected account’s {prior} month-end position snapshot only when no authoritative preceding state is available. It establishes opening positions for {name}; it is not a routine extra upload for every month.',
        'schwab_next_month_assignment_evidence':f'Use the selected account’s {following} evidence only when needed to resolve an assignment or exercise at the {name} month boundary. It supplements this month’s sources; it does not publish the next month.',
        'schwab_forex_transaction_report':f'Use the selected account’s Forex transaction export for the date range shown above. This is separate from the monthly Forex statement.',
        'schwab_forex_previous_statement':f'Use the same Forex account’s {prior} monthly statement to establish opening positions for {name} when the first daily snapshot follows trades.',
        'schwab_forex_monthly_statement':f'Use the selected account’s Forex monthly statement for {name}, separate from the securities Brokerage Statement.',
        'schwab_crypto_statement':f'Use the selected account’s crypto statement for {name}. Crypto sources are reviewed separately from brokerage and Forex results.',
    }
    return guidance.get(role,f'Use a document for the selected account and {name}; confirm its purpose before saving.')

from datetime import date
from types import SimpleNamespace

import pytest
from streamlit.testing.v1 import AppTest

from campaigniq.ui.account_data_page_view import position_rows, published_choices


def screen(*, writable=True, stale=True, fail_results=False, no_unfinished=False):
    code = '''
import streamlit as st
from types import SimpleNamespace
from uuid import UUID
from campaigniq.persistence.import_drafts import Draft
from campaigniq.persistence.signedin_account_data import InputAccount, InputAccounts
from campaigniq.ui.account_data_page_view import render
USER=object()
ACCOUNT=SimpleNamespace(id='account',name="Dennis' Brokerage Account",legacy=True)
key='signedin-input:registry:user:account'
st.session_state.setdefault('calls',[])
old=Draft(UUID(int=1),'scope',2026,10,2)
new=Draft(UUID(int=2),'scope',2026,11,3)
rows=(old,) if NO_UNFINISHED else (old,new)
class Gateway:
    _directory=SimpleNamespace(registry_id='registry')
    def bind(self,*a,**kw): raise AssertionError('No binding change authorized')
class Inputs:
    gateway=Gateway()
    publication_enabled=True
    multi_asset_enabled=False
    def saved_documents(self,user,account,identifier,revision):
        assert user is USER and account=='account'
        st.session_state.calls.append(('documents',str(identifier),revision))
        return dict(protected=identifier==old.id,documents=[dict(id='doc',role='schwab_brokerage_statement',purpose='Brokerage statement',filename='November.pdf',superseded=False)])
    def draft_screen(self,*a,**kw): raise AssertionError('Detached page already supplied')
    def no_trading_status(self,*a): return False
    def create(self,*a): raise AssertionError('Month must not be created on entry')
    def save(self,*a,**k): raise AssertionError('No upload selected')
    def publish(self,*a,**k): raise AssertionError('No publication approved')
    def results(self,user,account,identifier,revision):
        assert user is USER and account=='account' and identifier==old.id and revision==2
        st.session_state.calls.append(('results','2026-10'))
        if FAIL_RESULTS:raise ValueError('Changed receipt')
        return SimpleNamespace(month='2026-10',revision=2,original_documents=4,positions=(('DELL 2026-11-20 PUT 500','-2'),('AIPI','2000')),
            lots=(),realized=(('2026-10-27','DELL','2','5008.57','8117.32','-3108.75'),),brokerage_realized_usd='-3108.75',
            forex_settled_usd='0',forex_applicable=False,futures_applicable=False,forex_policy_approved=False,crypto_applicable=False,crypto_positions=())
class Legacy:
    def published_results(self,user,account,year,month):
        assert user is USER and account=='account' and (year,month)==(2026,9)
        st.session_state.calls.append(('legacy','2026-09'))
        return SimpleNamespace(month='2026-09',positions=(('AIPI','2000'),),lots=(),realized=(),brokerage_realized_usd='-10915.31',
            forex_settled_usd=None,crypto_status='No saved crypto results',crypto_positions=(),warnings=(),source_artifacts=9)
    def inventory(self,user,account):
        assert user is USER and account=='account'
        st.session_state.calls.append(('integrity',))
        return SimpleNamespace(artifact_count=214,active_drafts=26,document_versions=87)
service=SimpleNamespace(inputs=Inputs(),legacy=Legacy(),store=SimpleNamespace(registry_id='registry'))
overview=InputAccounts(True,4,(InputAccount('account','Dennis',False,WRITABLE,(('securities','2368'),)),),'user')
selected=st.session_state.get(key+':draft',str(old.id) if STALE else str(new.id))
page=dict(overview=overview,drafts=rows,selected=selected,retained_months=('2026-09','2026-10'),
    publication_statuses={str(old.id):True,**({} if NO_UNFINISHED else {str(new.id):False})},
    display=dict(published=selected==str(old.id),no_trading=False,inventory=dict(protected=False,documents=[])))
render(st,service,USER,'account',account=ACCOUNT,page_data=page)
'''
    for token,value in [('WRITABLE',writable),('STALE',stale),('FAIL_RESULTS',fail_results),('NO_UNFINISHED',no_unfinished)]:
        code=code.replace(token,repr(value))
    return AppTest.from_string(code).run(timeout=20)


def task(at,name):
    return next(r for r in at.radio if r.label=='Data task').set_value(name).run(timeout=20)


def test_prepare_resumes_unfinished_month_even_after_published_month_was_selected():
    at=screen()
    assert not at.exception and not at.error
    assert next(r for r in at.radio if r.label=='Data task').value=='Prepare a month'
    choice=next(s for s in at.selectbox if s.label=='Month to prepare')
    assert choice.options==['November 2026 · Draft']
    assert not any(b.label in ('Save broker binding','Check saved-data integrity','View published results') for b in at.button)
    assert not at.session_state['calls']
    next(r for r in at.radio if r.label=='Choose the monthly workflow').set_value('I traded').run()
    assert not at.error and not at.exception
    assert next(b for b in at.button if b.label=='Save document').disabled
    assert not any(b.label=='Publish month' for b in at.button)


def test_all_published_months_share_one_list_and_october_uses_modern_reader():
    at=task(screen(),'Published months')
    assert not at.exception and not at.error
    choice=next(s for s in at.selectbox if s.label=='Published month')
    assert choice.options==['October 2026','September 2026']
    assert ('results','2026-10') in at.session_state['calls']
    assert not any(c[0]=='legacy' for c in at.session_state['calls'])
    assert any('−$3,108.75' in m.value for m in at.markdown)
    assert not at.file_uploader
    assert not any(b.label in ('Save document','Publish month','Create or resume draft') for b in at.button)
    assert at.table[0].value.iloc[0]['Filename']=='November.pdf'


def test_older_month_stays_read_only_and_preserves_unknown_coverage():
    at=task(screen(),'Published months')
    next(s for s in at.selectbox if s.label=='Published month').select('2026-09').run()
    assert not at.exception and not at.error
    assert ('legacy','2026-09') in at.session_state['calls']
    assert any('−$10,915.31' in m.value for m in at.markdown)
    assert any('not available' in i.value for i in at.info)
    assert any('not treated as zero' in c.value for c in at.caption)


def test_view_only_preparation_has_no_writes_or_binding_controls():
    at=screen(writable=False)
    assert not at.exception and not at.error
    assert any('View access only' in i.value for i in at.info)
    assert not at.file_uploader
    assert not any(b.label in ('Save document','Publish month','Create or resume draft','Save broker binding') for b in at.button)


def test_integrity_is_explicit_and_separate_from_month_preparation():
    at=task(screen(),'Settings and troubleshooting')
    assert not at.exception and not at.error and not at.session_state['calls']
    next(b for b in at.button if b.label=='Check saved-data integrity').click().run()
    assert not at.exception and not at.error
    assert any(s.value=='Saved-data integrity check passed.' for s in at.success)
    assert any('do not indicate how many months' in c.value for c in at.caption)
    assert not any(s.label in ('Published month','Month to prepare') for s in at.selectbox)


def test_changed_publication_withholds_report():
    at=task(screen(fail_results=True),'Published months')
    assert not at.exception and at.error
    assert not at.dataframe and not at.table
    assert not any('October 2026 · Published' in h.value for h in at.subheader)


def test_all_complete_shows_explicit_start_form_without_creating_month():
    at=screen(no_unfinished=True)
    assert not at.exception and not at.error
    assert any('No unfinished month' in i.value for i in at.info)
    assert next(s for s in at.selectbox if s.label=='Month').value==11
    assert not at.session_state['calls']


def test_report_link_selects_exact_month_without_financial_action():
    at=task(screen(),'Published months')
    next(b for b in at.button if b.label=='Open Campaigns').click().run()
    assert not at.exception
    assert at.session_state['campaigniq_primary_view']=='Campaigns'
    assert at.session_state['campaigniq_range_start']==at.session_state['campaigniq_range_end']=='2026-10'


def test_position_quantities_units_expiration_and_sides_are_readable():
    rows=position_rows([('DELL 2026-11-20 PUT 500','-2'),('AIPI','2000'),('EUR/USD','-50000')])
    assert rows[0]=={'Instrument':'DELL Nov 20, 2026 $500 Put','Quantity':'2','Units':'Contracts','Long/Short':'Short'}
    assert rows[1]['Quantity']=='2,000' and rows[1]['Long/Short']=='Long'
    assert rows[2]['Quantity']=='50,000' and rows[2]['Units']=='Currency units'
    with pytest.raises(ValueError):position_rows([('A','NaN')])


def test_duplicate_new_publications_are_rejected():
    a=SimpleNamespace(id='a',year=2026,month=10);b=SimpleNamespace(id='b',year=2026,month=10)
    with pytest.raises(ValueError):published_choices(dict(drafts=[a,b],publication_statuses={'a':True,'b':True}))


def test_document_checklist_tracks_saved_reports_without_claiming_approval():
    from campaigniq.ui.account_data_page_view import document_checklist
    from campaigniq.account_crypto_statement_sources import PREVIOUS, CURRENT
    saved={'schwab_brokerage_statement',PREVIOUS,CURRENT}
    rows=document_checklist(saved,('Equities and options','Crypto'))
    assert rows[0]['Upload status']=='Saved'
    assert rows[1]['Upload status']=='Not saved'
    assert rows[-1]['Upload status']==rows[-2]['Upload status']=='Saved'
    assert len(document_checklist(saved,(),no_trading=True))==1
    assert all(r['Upload status'] in {'Saved','Not saved'} for r in rows)

"""Upload placement and source permissions in the real guided Data view."""
from pathlib import Path
from streamlit.testing.v1 import AppTest
from tests.test_monthly_review_cleanup import screen as base_screen


def screen(*, writable=True, published=False):
    base = base_screen(saved=True, published=published)
    code = Path(base._script_path).read_text()
    code = code.replace('not True,True,', 'not '+str(writable)+','+str(writable)+',') if not writable else code
    if not writable:
        code = code.replace("InputAccount('account-id','Second brokerage',not True,True,", "InputAccount('account-id','Second brokerage',False,False,")
    code = code.replace('class Service:\n', '''class Service:
    multi_asset_enabled=True
    def confirm_empty_futures_opening(self,*args,**kwargs):
        if not kwargs['confirm_empty_opening']:raise ValueError('Explicit opening confirmation required')
        st.session_state.calls.append('opening-confirmation')
    def confirm_empty_futures_closing(self,*args,**kwargs):
        if not kwargs['confirm_empty_closing']:raise ValueError('Explicit ending confirmation required')
        st.session_state.calls.append('ending-confirmation')
    def futures_preview(self,*args):raise AssertionError('Preview was not requested')
    def save_futures_statement(self,*args,**kwargs):raise AssertionError('No file chosen')
    def review_crypto_statements(self,*args):raise AssertionError('No PDFs chosen')
    def save_crypto_statement_sources(self,*args,**kwargs):raise AssertionError('No source review approved')
''', 1)
    code = code.replace('render(st,Service(),USER,deployment=True)', '''
st.session_state['layout_events']=[]
class TraceUI:
    def __getattr__(self,name):
        value=getattr(st,name)
        if name not in {'subheader','file_uploader'}:return value
        def call(label,*args,**kwargs):
            st.session_state.layout_events.append(label)
            return value(label,*args,**kwargs)
        return call
render(TraceUI(),Service(),USER,deployment=True)
''')
    return AppTest.from_string(code).run(timeout=20)


def traded(at, markets):
    next(r for r in at.radio if r.label=='Choose the monthly workflow').set_value('I traded').run()
    at.multiselect[0].set_value(markets).run()
    return at


def test_futures_and_crypto_uploads_are_in_documents_before_monthly_review():
    at=traded(screen(),['Equities and options','Forex','Futures','Crypto'])
    assert not at.exception and not at.error
    events=at.session_state['layout_events']
    for label in ('Broker document','Futures monthly statement PDF','Previous month crypto statement PDF','Current month crypto statement PDF'):
        assert events.index('2. Documents') < events.index(label) < events.index('3. Review and publish')
    assert len(at.get('file_uploader'))==4
    assert any(e.label=='Futures documents and source checks' and e.proto.expanded for e in at.expander)
    assert any(e.label=='Crypto documents and source checks' and e.proto.expanded for e in at.expander)
    assert any('dedicated upload sections below' in c.value for c in at.caption)
    assert not at.session_state['calls']


def test_unselected_markets_do_not_show_dedicated_uploaders():
    at=traded(screen(),['Equities and options'])
    assert not at.exception and not at.error
    assert [u.label for u in at.get('file_uploader')]==['Broker document']
    assert not any(e.label in ('Futures documents and source checks','Crypto documents and source checks') for e in at.expander)


def test_missing_futures_statement_does_not_save_or_publish():
    at=traded(screen(),['Equities and options','Futures'])
    next(b for b in at.button if b.label=='Save futures statement').click().run()
    assert not at.exception and any('Choose the futures statement PDF' in e.value for e in at.error)
    assert not at.session_state['calls']


def test_crypto_still_requires_both_pdfs_before_source_review():
    at=traded(screen(),['Equities and options','Crypto'])
    next(b for b in at.button if b.label=='Review crypto sources').click().run()
    assert not at.exception and any('both monthly crypto statement PDFs' in e.value for e in at.error)
    assert not at.session_state['calls']


def test_owner_opening_confirmation_remains_explicit():
    at=traded(screen(),['Equities and options','Futures'])
    next(b for b in at.button if b.label=='Save empty futures opening confirmation').click().run()
    assert not at.exception and any('Explicit opening confirmation required' in e.value for e in at.error)
    assert not at.session_state['calls']


def test_view_only_user_has_no_document_upload_or_source_save_controls():
    at=traded(screen(writable=False),['Equities and options','Futures','Crypto'])
    assert not at.exception and not at.error
    assert any('View access only' in i.value for i in at.info)
    assert not at.get('file_uploader')
    assert not any(b.label in ('Save futures statement','Save reviewed crypto sources','Save empty futures opening confirmation','Publish month') for b in at.button)
    assert not at.session_state['calls']


def test_published_month_has_no_new_document_controls():
    at=screen(published=True)
    assert not at.exception and not at.error
    assert not at.get('file_uploader') and not at.radio
    assert not any(b.label in ('Save futures statement','Save reviewed crypto sources','Publish month') for b in at.button)


def test_document_history_is_read_only_and_uses_plain_language():
    at=screen()
    assert not at.exception and not at.error
    assert any(e.label=='Document history' for e in at.expander)
    assert not any(e.label=='Upload and recovery history' for e in at.expander)
    assert any('earlier versions kept after replacements or corrections' in c.value for c in at.caption)
    assert not at.session_state['calls']

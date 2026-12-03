from copy import deepcopy,copy
import pytest
from campaigniq.account_market_selection import ROLE,validate
from tests.test_gain_loss_association import saving,context,bound_context


def test_choices_survive_new_service_and_preserve_sources(saving):
    c=saving;repo=c.repositories[c.account];draft=repo.get(c.selected.id);before=dict(repo.docs)
    assert c.associated.market_selection(c.admin,c.account,draft.id,draft.revision) is None
    markets=['Equities and options','Forex','Futures','Crypto']
    rev=c.associated.save_market_selection(c.admin,c.account,draft.id,draft.revision,markets)
    fresh=copy(c.associated)
    assert fresh.market_selection(c.admin,c.account,draft.id,rev)==markets
    assert all(repo.docs[k]==v for k,v in before.items())
    assert c.associated.save_market_selection(c.admin,c.account,draft.id,rev,markets)==rev
    rev=c.associated.save_market_selection(c.admin,c.account,draft.id,rev,['Crypto'])
    assert fresh.market_selection(c.admin,c.account,draft.id,rev)==['Crypto']


@pytest.mark.parametrize('case',['foreign','stale','published','failure'])
def test_rejected_saves_preserve_draft(saving,monkeypatch,case):
    c=saving;repo=c.repositories[c.account];draft=repo.get(c.selected.id);before=deepcopy(repo.__dict__)
    user=c.member if case=='foreign' else c.admin
    revision=draft.revision-1 if case=='stale' else draft.revision
    if case=='published':monkeypatch.setattr(c.artifacts[c.account],'list_keys',lambda **kw:('published',))
    if case=='failure':
        def fail(*a,**kw):raise ValueError('Injected failure')
        monkeypatch.setattr(repo,'upload',fail)
    with pytest.raises((ValueError,PermissionError)):
        c.associated.save_market_selection(user,c.account,draft.id,revision,['Futures','Crypto'])
    repo=c.repositories[c.account]
    assert repo.rows==before['rows'] and repo.docs==before['docs'] and repo.originals==before['originals']


@pytest.mark.parametrize('value',[[],['Unknown'],['Crypto','Crypto'],'Crypto',[True]])
def test_invalid_choices(value):
    with pytest.raises(ValueError):validate(value)


def test_corrupt_choices_are_not_silently_replaced(saving):
    c=saving;repo=c.repositories[c.account];draft=repo.get(c.selected.id)
    rev=c.associated.save_market_selection(c.admin,c.account,draft.id,draft.revision,['Crypto'])
    repo.docs[draft.id,ROLE]=('monthly-market-choices.json','text/plain',b'{}')
    with pytest.raises(ValueError):c.associated.save_market_selection(c.admin,c.account,draft.id,rev,['Futures'])


def test_ui_saved_choices_return_in_fresh_browser_session(tmp_path):
    from pathlib import Path
    from streamlit.testing.v1 import AppTest
    from tests.test_monthly_review_cleanup import screen
    base=screen(saved=True)
    store=tmp_path/'choices.json'
    code=Path(base._script_path).read_text().replace('class Service:\n',f'''class Service:
    def market_selection(self,*args):
        import json
        from pathlib import Path
        path=Path({str(store)!r})
        return json.loads(path.read_text()) if path.exists() else None
    def save_market_selection(self,*args):
        import json
        from pathlib import Path
        Path({str(store)!r}).write_text(json.dumps(args[-1]))
        st.session_state['source_revision']=st.session_state.get('source_revision',0)+1
''',1)
    first=AppTest.from_string(code).run(timeout=20)
    first.radio[0].set_value('I traded').run()
    choices=['Equities and options','Forex','Futures','Crypto']
    first.multiselect[0].set_value(choices).run()
    assert not store.exists() # Displaying/changing the widget cannot implicitly write.
    next(b for b in first.button if b.label=='Save market choices').click().run()
    assert not first.exception and not first.error
    second=AppTest.from_string(code).run(timeout=20)
    second.radio[0].set_value('I traded').run()
    assert second.multiselect[0].value==choices
    assert not second.exception and not second.error


def test_choices_are_scoped_to_month_and_account(saving):
    c=saving;repo=c.repositories[c.account];draft=repo.get(c.selected.id)
    rev=c.associated.save_market_selection(c.admin,c.account,draft.id,draft.revision,['Futures','Crypto'])
    following=c.associated.create(c.admin,c.account,2026,11)
    assert c.associated.market_selection(c.admin,c.account,following.id,following.revision) is None
    # Even a coherently copied document cannot be adopted by a different month.
    repo.docs[following.id,ROLE]=repo.docs[draft.id,ROLE]
    with pytest.raises(ValueError,match='differ'):
        c.associated.market_selection(c.admin,c.account,following.id,following.revision)
    assert c.associated.market_selection(c.admin,c.account,draft.id,rev)==['Futures','Crypto']


def test_post_write_verification_failure_rolls_back(saving,monkeypatch):
    c=saving;repo=c.repositories[c.account];draft=repo.get(c.selected.id);before=deepcopy(repo.__dict__)
    actual=repo.upload
    def corrupt(*args,**kwargs):
        rev=actual(*args,**kwargs)
        repo.docs[draft.id,ROLE]=('choices.json','text/plain',b'{}')
        return rev
    monkeypatch.setattr(repo,'upload',corrupt)
    with pytest.raises(ValueError):c.associated.save_market_selection(c.admin,c.account,draft.id,draft.revision,['Crypto'])
    current=c.repositories[c.account]
    assert current.rows==before['rows'] and current.docs==before['docs'] and current.originals==before['originals']

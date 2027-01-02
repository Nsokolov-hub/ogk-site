from app.catalog.settings import get_setting


def test_management_is_admin_only_and_older_settings_clients_preserve_source_policies(signed_in, admin, sessions):
    viewer = signed_in('catalog')
    assert viewer.get('/competitors/management').status_code == 403
    assert viewer.post('/competitors/management', {'action': 'configure', 'source': 'chimmed', 'enabled': False}).status_code == 403
    assert admin.get('/competitors/management').status_code == 200
    answer = admin.post('/competitors/management', {'action': 'configure', 'source': 'chimmed', 'policy': {'priority': 5}})
    assert answer.status_code == 200, answer.text
    answer = admin.put('/settings/competitor_stock', {'value': {'sources': ['chimmed'], 'pause_seconds': 3}})
    assert answer.status_code == 200, answer.text
    with sessions() as db:
        assert get_setting(db, 'competitor_stock')['source_policies']['chimmed'] == {'priority': 5}

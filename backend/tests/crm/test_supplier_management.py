"""The signed administrative channel, bounded history and idempotent management actions."""

import hashlib
import hmac
import json
import time

from sqlalchemy import select

from app.catalog import stock_scheduler
from app.catalog.models import SupplierOfferChange
from app.catalog.settings import get_setting
from app.core.config import settings
from app.core.db import utcnow
from app.crm.models import CrmEvent
from app.main import app

URL = '/api/v1/crm/stock-management'
SECRET = 'management-tests-secret'


def signed(client, payload, *, secret=SECRET):
    body = json.dumps(payload).encode()
    stamp = str(int(time.time()))
    signature = hmac.new(secret.encode(), stamp.encode() + b'.' + body, hashlib.sha256).hexdigest()
    return client.post(URL, content=body, headers={'X-CRM-Timestamp': stamp, 'X-CRM-Signature': 'sha256=' + signature})


def command(client, body, request_id):
    return signed(client, {'command': body, 'actor': 'crm-admin-key', 'request_id': request_id * 64})


def test_management_permissions_source_configuration_and_replay(client, sessions, monkeypatch):
    monkeypatch.setattr(settings, 'crm_events_secret', SECRET)
    monkeypatch.setattr(settings, 'crm_events_allowed_ips', '')
    monkeypatch.setattr(settings, 'competitor_stock_enabled', True)
    assert URL not in app.openapi()['paths']
    assert client.post(URL, json={}).status_code == 401
    assert signed(client, {}, secret='wrong').status_code == 401
    monkeypatch.setattr(settings, 'crm_events_allowed_ips', '10.0.0.0/8')
    assert signed(client, {}).status_code == 403
    monkeypatch.setattr(settings, 'crm_events_allowed_ips', '')
    status = signed(client, {})
    assert status.status_code == 200, status.text
    assert status.json()['sources']['chimmed']['stock_enabled'] is True
    assert status.json()['issues'] == []
    assert signed(client, {'source': 'unknown'}).status_code == 422
    invalid = command(client, {'action': 'configure', 'source': 'chimmed', 'policy': {'pause_seconds': 0}}, '1')
    assert invalid.status_code == 422
    edit = {'action': 'configure', 'source': 'chimmed', 'policy': {'pause_seconds': 15, 'priority': 3}}
    assert command(client, edit, '2').json() == {'changed': True}
    assert command(client, edit, '2').json() == {'changed': True}
    assert command(client, {**edit, 'enabled': False}, '2').status_code == 409
    assert command(client, {'action': 'configure', 'source': 'laverna', 'feed_enabled': True}, '3').status_code == 200
    assert command(client, {'action': 'configure', 'source': 'laverna', 'enabled': True}, '4').status_code == 422
    assert command(client, {'action': 'run', 'source': 'chimmed'}, '5').json()['changed']
    assert command(client, {'action': 'cancel', 'source': 'chimmed'}, '6').json()['changed']
    with sessions.begin() as db:
        config = get_setting(db, 'competitor_stock')
        assert config['source_policies']['chimmed'] == {'pause_seconds': 15, 'priority': 3}
        assert config['authorized_feed_sources'] == ['laverna']
        assert 'chimmed' in stock_scheduler.commands(db, 'discovery')['cancelled']
        assert len(list(db.scalars(select(CrmEvent)))) == 4
    payload = signed(client, {}).json()
    assert payload['sources']['laverna']['feed_enabled'] is True
    assert payload['sources']['laverna']['stock_enabled'] is False


def test_anomaly_review_is_auditable_and_does_not_expose_unbounded_row_ids(client, sessions, monkeypatch):
    monkeypatch.setattr(settings, 'crm_events_secret', SECRET)
    monkeypatch.setattr(settings, 'crm_events_allowed_ips', '')
    with sessions.begin() as db:
        issue = SupplierOfferChange(source='chimmed', observed_at=utcnow(), kind='mass_withdrawal', state='pending',
                                    details={'row_ids': list(map(str, range(1000)))})
        db.add(issue)
        db.flush()
        issue_id = issue.id
        db.add(SupplierOfferChange(source='diam', observed_at=utcnow(), kind='invalid_offer', state='pending'))
    view = signed(client, {'source': 'chimmed'}).json()
    assert len(view['issues']) == 1
    assert view['issues'][0]['details']['row_count'] == 1000
    assert len(view['issues'][0]['details']['sample_row_ids']) == 20
    assert 'row_ids' not in view['issues'][0]['details']
    answer = command(client, {'action': 'review', 'issue_id': issue_id, 'approve': False}, '7')
    assert answer.status_code == 200, answer.text
    assert answer.json()['review']['state'] == 'rejected'
    assert not signed(client, {'source': 'chimmed'}).json()['issues']
    with sessions() as db:
        assert db.get(SupplierOfferChange, issue_id).resolved_by == 'CRM:crm-admin-key'

import hashlib
import hmac
import json
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier

import pytest
from sqlalchemy import select

from app.admin.models import AuditEntry
from app.catalog import competitors
from app.catalog.models import Brand, Category, CompetitorOffer, ControlledEntry, Packaging, Product, ProductCategory
from app.catalog.normalize import compact
from app.catalog.settings import set_setting
from app.core.db import utcnow
from app.crm import stock_exchange
from app.crm.events import EventIn, apply
from tests.crm.test_stock_catalog import SECRET, ask, link, product  # noqa: F401


def _event(client, event_id, rows, *, crm_id='crm-item', secret=SECRET):
    body = json.dumps({'id': event_id, 'type': stock_exchange.KIND,
                       'data': {'crm_product_id': crm_id, 'rows': rows}}, ensure_ascii=False).encode()
    stamp = str(int(time.time()))
    signature = hmac.new(secret.encode(), stamp.encode() + b'.' + body, hashlib.sha256).hexdigest()
    return client.post('/api/v1/crm/events', content=body, headers={
        'Content-Type': 'application/json', 'X-CRM-Timestamp': stamp, 'X-CRM-Signature': 'sha256=' + signature,
        'X-CRM-Event-Id': event_id,
    })


def _offer(db, key, *, number='TEST160-5G', name='Проверенный аналитический стандарт', brand='Sigma-Aldrich',
           pack='5 г', cas='58-08-2', seen=None, url=None, identity_confirmed=True):
    value = CompetitorOffer(id=key, source='chimmed', external_id=key, brand_name=brand,
                            catalog_number=number, catalog_number_norm=compact(number), name=name, pack=pack, cas=cas,
                            url=url or f'https://chimmed-new.ru/products/{key}', quantity=2, price='private',
                            seen_at=seen or utcnow(), identity_confirmed=identity_confirmed)
    db.add(value)
    return value


def _rows(client, mode, ids):
    response = ask(client, {'mode': mode, 'selected_ids': ids, 'include_import': True, 'include_sources': False})
    assert response.status_code == 200, response.text
    data = response.json()
    assert data['sources'] == []
    return data['items']


def _selected(row, mode):
    return {'mode': mode, 'id': row['id'], 'identity': stock_exchange.fingerprint(row['import_candidate'])}


def test_approval_publishes_exact_packs_and_replayed_event_keeps_one_card(client, sessions):
    with sessions.begin() as db:
        db.add(Brand(id='sigma', slug='sigma-aldrich', name='Sigma-Aldrich'))
        _offer(db, 'fresh')
        _offer(db, 'expired', number='TEST160-10G', pack='10 г', seen=utcnow() - timedelta(hours=8))
    reviewed = _rows(client, 'review', ['expired', 'fresh'])
    assert {row['id']: row['fresh'] for row in reviewed} == {'expired': False, 'fresh': True}
    selected = [_selected(row, 'review') for row in reviewed]
    assert _event(client, 'approved', selected, secret='bad').status_code == 401
    answer = _event(client, 'approved', selected)
    assert answer.status_code == 200, answer.text
    identifier = answer.json()['site_product_id']
    with sessions() as db:
        card = db.get(Product, identifier)
        assert card and card.status == 'published' and card.availability == 'on_order'
        slug = card.slug
        packs = {pack.catalog_number: pack for pack in db.scalars(select(Packaging).where(
            Packaging.product_id == identifier))}
        assert set(packs) == {'TEST160-5G', 'TEST160-10G'}
        assert all(pack.availability == 'on_order' for pack in packs.values())
        assert db.get(CompetitorOffer, 'fresh').packaging_id == packs['TEST160-5G'].id
        assert db.get(CompetitorOffer, 'expired').packaging_id == packs['TEST160-10G'].id
        pack_ids = [f'{identifier}:{pack.id}' for pack in packs.values()]
        initial_version = card.version
    views = _rows(client, 'catalog', pack_ids)
    assert [row['article'] for row in views] == ['TEST160-5G']
    public = client.get(f'/api/v1/public/products/{slug}')
    assert public.status_code == 200, public.text
    assert 'chimmed-new.ru' not in public.text and 'private' not in public.text
    assert _event(client, 'approved', selected).json() == answer.json()
    assert _event(client, 'approved', selected, crm_id='different-crm-item').status_code == 422
    assert _event(client, 'approved-repeat-selection', selected).json() == answer.json()
    with sessions() as db:
        assert [row.id for row in db.scalars(select(Product))] == [identifier]
        assert db.get(Product, identifier).version == initial_version
        assert len(list(db.scalars(select(AuditEntry)))) == 1


@pytest.mark.parametrize(('changes', 'reason'), [
    ({'brand': ''}, 'производителя'),
    ({'number': ''}, 'артикула'),
    ({'pack': '10 г'}, 'противоречат'),
    ({'cas': '58-08-3'}, 'CAS'),
    ({'url': 'https://other.invalid/catalog/fake/'}, 'адрес'),
    ({'identity_confirmed': False}, 'неоднозначную'),
    ({'identity_confirmed': None}, 'обновить данные'),
    ({'name': 'USP-NF Online subscription'}, 'исключён'),
    ({'name': 'Name from register', 'cas': '103-90-2'}, 'Подконтрольная'),
])
def test_review_declines_unreliable_or_restricted_identity(client, sessions, changes, reason):
    with sessions.begin() as db:
        db.add(Brand(id='sigma', slug='sigma-aldrich', name='Sigma-Aldrich'))
        db.add(ControlledEntry(list_name='pp681', name='Name from register',
                               cas=['103-90-2'], names=['Name from register']))
        _offer(db, 'test', **changes)
    row, = _rows(client, 'review', ['test'])
    assert reason in row['import_candidate']['reason']
    response = _event(client, 'rejected', [_selected(row, 'review')])
    assert response.status_code == 422 and response.json()['code'] == 'STOCK_IMPORT_CHANGED'
    with sessions() as db:
        assert db.scalar(select(Product)) is None


def test_review_cannot_promote_a_draft_from_a_hidden_category(client, sessions):
    with sessions.begin() as db:
        card, _ = product(db, '160', status='moderation')
        hidden = Category(slug='private', path='hidden/private', name_ru='Скрытый раздел')
        db.add(hidden)
        db.flush()
        db.add(ProductCategory(product_id=card.id, category_id=hidden.id))
        set_setting(db, 'hidden_categories', ['hidden'])
        _offer(db, 'hidden-row', brand='Test manufacturer', number=f'{card.catalog_number}-5G')
    row, = _rows(client, 'review', ['hidden-row'])
    assert 'закрыт' in row['import_candidate']['reason']
    assert _event(client, 'rejected', [_selected(row, 'review')]).status_code == 422
    with sessions() as db:
        assert db.get(Product, '160').status == 'moderation'


def test_catalog_at_delivery_checks_current_availability_and_pack_owner(client, sessions):
    now = utcnow()
    with sessions.begin() as db:
        card, packs = product(db, 'sku160', packs=2)
        other, _ = product(db, 'different', own=True)
        current = _offer(db, 'catalog-row', brand='Test manufacturer', number=f'{card.catalog_number}-1G', pack='1 г')
        current.product_id, current.packaging_id = card.id, packs[0].id
        valid_key, second_key, wrong_key = (f'{card.id}:{packs[0].id}', f'{card.id}:{packs[1].id}',
                                            f'{other.id}:{packs[0].id}')
    row, = _rows(client, 'catalog', [valid_key, second_key, wrong_key])
    selected = _selected(row, 'catalog')
    malformed = ask(client, {'mode': 'catalog', 'selected_ids': ['sku160:pack:invalid']})
    assert malformed.status_code == 422
    assert _event(client, 'foreign-pack', [{**selected, 'id': wrong_key}]).status_code == 422
    with sessions.begin() as db:
        db.get(CompetitorOffer, 'catalog-row').seen_at = now - timedelta(hours=10)
    result = _event(client, 'old-stock', [selected])
    assert result.status_code == 422 and 'больше не подтверждено' in result.json()['message']
    with sessions() as db:
        assert db.get(Product, 'sku160').crm_product_id is None


@pytest.mark.parametrize(('cas', 'supplier_title', 'passes'), [
    ('58-08-2', 'Аналитический стандарт', False),
    (None, 'Аналитический стандарт', False),
    ('103-90-2', 'Аналитический стандарт', True),
    ('103-90-2', 'Caffeine, USP Reference Standard', False),
])
def test_review_checks_cross_brand_channel_before_promotion(client, sessions, cas, supplier_title, passes):
    with sessions.begin() as db:
        db.add(Brand(id='sigma', slug='sigma-aldrich', name='Sigma-Aldrich'))
        usp = Brand(id='usp', slug='usp', name='USP')
        db.add(usp)
        db.flush()
        card, _ = product(db, '300', brand=usp)
        card.cas = '58-08-2'
        _offer(db, 'sigma-observed', number=f'{card.catalog_number}-5G', name=supplier_title, cas=cas)
    row, = _rows(client, 'review', ['sigma-observed'])
    assert ('reason' not in row['import_candidate']) is passes
    if not passes:
        assert 'канала поставки' in row['import_candidate']['reason']
    result = _event(client, 'cross-brand', [_selected(row, 'review')])
    assert result.status_code == (200 if passes else 422), result.text


def test_crawler_marks_ambiguous_offers_and_reenables_the_row_only_after_clean_evidence(client, sessions):
    with sessions.begin() as db:
        db.add(Brand(id='sigma', slug='sigma-aldrich', name='Sigma-Aldrich'))
        db.flush()
        first = competitors.Offer('123', 'Sigma-Aldrich', 'AB700-5G', 'Аналитический стандарт',
                                  'https://chimmed-new.ru/products/sample', cas='58-08-2', pack='5 г')
        conflict = competitors.Offer('123', 'Sigma-Aldrich', 'AB700-10G', 'Аналитический стандарт',
                                     first.url, cas='58-08-2', pack='10 г')
        competitors.save(db, 'chimmed', [first, conflict], competitors.Brands(db), utcnow())
        stored = db.scalar(select(CompetitorOffer))
        assert stored and stored.identity_confirmed is False
        key = stored.id
    review, = _rows(client, 'review', [key])
    assert 'неоднозначную' in review['import_candidate']['reason']
    with sessions.begin() as db:
        competitors.save(db, 'chimmed', [first], competitors.Brands(db), utcnow())
        assert db.get(CompetitorOffer, key).identity_confirmed is True
    review, = _rows(client, 'review', [key])
    assert 'reason' not in review['import_candidate']


def test_postgres_concurrent_deliveries_reuse_one_receipt(client, sessions, engine):
    if engine.dialect.name != 'postgresql':
        pytest.skip('Concurrent transaction locking uses PostgreSQL advisory locks.')
    with sessions.begin() as db:
        db.add(Brand(id='sigma', slug='sigma-aldrich', name='Sigma-Aldrich'))
        _offer(db, 'concurrent')
    row, = _rows(client, 'review', ['concurrent'])
    event = EventIn(id='concurrent-event', type=stock_exchange.KIND,
                    data={'crm_product_id': 'same-crm', 'rows': [_selected(row, 'review')]})
    ready = Barrier(2, timeout=5)

    def deliver():
        with sessions.begin() as db:
            ready.wait()
            return apply(db, event)

    with ThreadPoolExecutor(max_workers=2) as pool:
        one, two = pool.submit(deliver), pool.submit(deliver)
        assert one.result(timeout=10) == two.result(timeout=10)
    with sessions() as db:
        assert len(list(db.scalars(select(Product)))) == len(list(db.scalars(select(AuditEntry)))) == 1

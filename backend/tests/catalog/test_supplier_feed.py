import csv
import json
from datetime import timedelta

import pytest
from sqlalchemy import func, select

from app.catalog import competitors, supplier_feed
from app.catalog.importer.run import write_xlsx
from app.catalog.models import Brand, CompetitorOffer, Product, SupplierFeedObservation, SupplierOfferChange
from app.catalog.settings import get_setting, set_setting
from app.core.db import utcnow


def raw(now, **updates):
    return {'external_id': 'A01', 'manufacturer': 'Agilent', 'article': 'A1234', 'name': 'Chromatography standard',
            'url': 'https://klad.skygen.com/catalog/example/', 'pack': '1 g', 'availability': 'in_stock',
            'quantity': '2', 'price': '1500,50', 'currency': 'RUB', 'observed_at': now.isoformat(),
            'characteristics': 'Supplier specification', **updates}


def enable(db):
    config = dict(get_setting(db, 'competitor_stock'))
    config['authorized_feed_sources'] = ['skygen']
    set_setting(db, 'competitor_stock', config)


def test_preview_and_apply_with_paused_web_source_and_idempotency(sessions, tmp_path):
    now = utcnow()
    stamp = now - timedelta(minutes=5)
    path = tmp_path / 'feed.json'
    path.write_text(json.dumps([raw(stamp)]), encoding='utf-8')
    records = supplier_feed.load(path, 'skygen', now)
    with sessions.begin() as db:
        enable(db)
        db.add(Brand(name='Agilent', slug='agilent'))
        preview = supplier_feed.import_feed(db, 'skygen', records, now, stage_catalog=True)
        assert preview['positive'] == 1 and preview['moderation']['created'] == 1
        assert db.scalar(select(func.count()).select_from(SupplierFeedObservation)) == 0
        assert db.scalar(select(func.count()).select_from(CompetitorOffer)) == 0
        assert db.scalar(select(func.count()).select_from(Product)) == 0
        result = supplier_feed.import_feed(db, 'skygen', records, now, apply=True, stage_catalog=True)
        assert result['positive'] == 1 and result['moderation']['created'] == 1
        assert 'skygen' not in competitors.stock_sources(db)
        assert db.scalar(competitors.fresh_offers(db, now)) is not None
        feed = db.scalar(select(SupplierFeedObservation))
        assert feed.raw['price'] == '1500,50' and feed.normalized['price_amount'] == '1500.50'
        assert feed.normalized['characteristics'] == 'Supplier specification'
        second = supplier_feed.import_feed(db, 'skygen', records, now, apply=True, stage_catalog=True)
        assert second['unchanged'] == 1 and second['positive'] == 0 and second['moderation']['created'] == 0
        assert db.scalar(select(func.count()).select_from(SupplierOfferChange).where(
            SupplierOfferChange.kind == 'feed_observation')) == 1


def test_unknown_availability_and_absent_price_do_not_replace_confirmed_stock(sessions):
    now = utcnow()
    with sessions.begin() as db:
        enable(db)
        first = supplier_feed.normalize('skygen', raw(now - timedelta(minutes=10)), now)
        supplier_feed.import_feed(db, 'skygen', [first], now, apply=True)
        unknown = supplier_feed.normalize('skygen', raw(now, availability='unknown', quantity=None, price=None), now)
        supplier_feed.import_feed(db, 'skygen', [unknown], now, apply=True)
        offer = db.scalar(competitors.fresh_offers(db, now))
        assert offer.quantity == 2 and offer.price == '1500,50 RUB'
        latest = db.scalar(select(SupplierFeedObservation))
        assert latest.normalized['availability'] == 'unknown'
        assert latest.normalized['last_confirmed_availability'] == 'in_stock'
        assert latest.normalized['last_quantity'] == 2 and latest.normalized['price_amount'] == '1500.50'
        no_stock = supplier_feed.normalize('skygen', raw(now + timedelta(minutes=1), availability='out_of_stock',
                                                         quantity=None), now + timedelta(minutes=1))
        assert supplier_feed.import_feed(db, 'skygen', [no_stock], now + timedelta(minutes=1), apply=True)['negative'] == 1
        assert db.scalar(competitors.fresh_offers(db, now + timedelta(minutes=1))) is None


def test_validation_rejects_bad_price_or_quantity_and_foreign_urls(tmp_path):
    now = utcnow()
    for changes in ({'price': '0'}, {'quantity': '0'}, {'url': 'https://example.com/product'},
                    {'observed_at': '2026-01-01'}, {'availability': 'fictitious'}):
        with pytest.raises(ValueError):
            supplier_feed.normalize('skygen', raw(now, **changes), now)
    path = tmp_path / 'feed.json'
    path.write_text(json.dumps([raw(now), raw(now)]), encoding='utf-8')
    with pytest.raises(ValueError, match='Повтор'):
        supplier_feed.load(path, 'skygen', now)


@pytest.mark.parametrize('suffix', ['csv', 'xlsx'])
def test_authorized_tabular_feed_with_column_mapping(tmp_path, suffix):
    now = utcnow()
    row = raw(now)
    mapping = {field: f'Column {index}' for index, field in enumerate(row)}
    mapping_path = tmp_path / 'mapping.json'
    mapping_path.write_text(json.dumps(mapping), encoding='utf-8')
    path = tmp_path / f'dated.{suffix}'
    matrix = [list(mapping.values()), list(row.values())]
    if suffix == 'xlsx':
        write_xlsx(path, matrix)
    else:
        with path.open('w', encoding='utf-8-sig', newline='') as stream:
            csv.writer(stream, delimiter=';').writerows(matrix)
    records = supplier_feed.load(path, 'skygen', now, mapping_path)
    assert len(records) == 1 and records[0].offer.catalog_number == row['article']
    assert records[0].offer.quantity == 2
    assert records[0].normalized['price_amount'] == '1500.50'

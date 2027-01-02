import importlib.util
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import func, select

from app.catalog import competitors, stock_quality
from app.catalog.models import CompetitorOffer, SupplierOfferChange
from app.catalog.settings import get_setting, set_setting
from app.catalog.stock_sources.base import Page
from app.core.db import as_utc, utcnow
from tests.catalog.test_chimmed_actual_stock import offer, product


@pytest.mark.parametrize(('raw', 'amount', 'currency'), [
    ('25 798,28 руб.', Decimal('25798.28'), 'RUB'),
    ('62 049.60 ₽', Decimal('62049.60'), 'RUB'),
    ('USD 1,230.45', Decimal('1230.45'), 'USD'),
    ('1.234,56 EUR', Decimal('1234.56'), 'EUR'),
    ('1.500 ₽', None, 'RUB'),
    ('1000', Decimal('1000'), None),
    ('Цена по запросу', None, None),
])
def test_price_normalizes_only_unambiguous_amount_and_currency(raw, amount, currency):
    assert stock_quality.price_value(raw) == (raw, amount, currency)


@pytest.mark.parametrize('raw', ['0 ₽', '-15 ₽', '12 34 ₽', '12 ₽/кг', '', '150–300 ₽'])
def test_invalid_or_different_price_basis_cannot_create_a_numeric_price(raw):
    assert stock_quality.price_value(raw) is None


def test_idempotent_history_unknown_values_and_malformed_rows_preserve_evidence(sessions):
    now = utcnow()
    with sessions.begin() as db:
        item = product(db)
        brands = competitors.Brands(db)
        value = offer()
        value.price, value.quantity = '100 ₽', 5
        competitors.save_page(db, 'chimmed', Page(offers=[value]), brands, now)
        competitors.save_page(db, 'chimmed', Page(offers=[value]), brands, now + timedelta(minutes=1))
        assert db.scalar(select(func.count()).select_from(SupplierOfferChange)) == 1
        row = db.scalars(select(CompetitorOffer)).one()
        identifier = row.id
        value.price, value.quantity = None, None
        confirmed_price_at = row.price_at
        competitors.save_page(db, 'chimmed', Page(offers=[value]), brands, now + timedelta(minutes=2))
        assert row.id == identifier and item.supplier_stock and row.quantity is None
        assert row.last_quantity == 5 and as_utc(row.last_quantity_at) == now + timedelta(minutes=1)
        assert row.price_amount == Decimal(100) and row.price_currency == 'RUB' and row.price_at == confirmed_price_at
        seen = row.seen_at
        value.quantity = -1
        page = Page(offers=[value])
        competitors.save_page(db, 'chimmed', page, brands, now + timedelta(minutes=3))
        assert page.incomplete == 'invalid_supplier_row' and row.seen_at == seen
        assert row.last_quantity == 5 and row.price == '100 ₽'
        assert db.scalar(select(func.count()).select_from(SupplierOfferChange).where(
            SupplierOfferChange.state == 'pending')) == 1


def test_price_and_quantity_anomalies_wait_for_verified_manual_decision(sessions):
    now = utcnow()
    with sessions.begin() as db:
        product(db)
        brands = competitors.Brands(db)
        value = offer()
        value.price, value.quantity = '100 ₽', 5
        competitors.save_page(db, 'chimmed', Page(offers=[value]), brands, now)
        value.price, value.quantity = '1500 ₽', 200
        updated = now + timedelta(minutes=5)
        page = Page(offers=[value])
        competitors.save_page(db, 'chimmed', page, brands, updated)
        row = db.scalars(select(CompetitorOffer)).one()
        assert page.incomplete == 'price_anomaly'
        assert row.price == '100 ₽' and row.quantity is None and row.last_quantity == 5
        issues = {issue.kind: issue for issue in db.scalars(select(SupplierOfferChange).where(
            SupplierOfferChange.state == 'pending'))}
        assert issues.keys() == {'price_anomaly', 'quantity_anomaly'}
        for issue in issues.values():
            decision = stock_quality.resolve_issue(db, issue.id, True, 'admin', updated)
            assert decision['state'] == 'approved' and decision['resolved_by'] == 'admin'
        assert row.price_amount == Decimal(1500) and row.quantity == 200 and row.last_quantity == 200
        with pytest.raises(ValueError):
            stock_quality.resolve_issue(db, issues['price_anomaly'].id, True, 'admin', updated)


def _many_offers(db, now):
    product(db)
    brands = competitors.Brands(db)
    values = [offer() for _ in range(12)]
    for index, value in enumerate(values, 100):
        value.external_id = str(index)
        value.quantity = 1
    competitors.save_page(db, 'chimmed', Page(offers=values), brands, now)
    return brands, values


def test_mass_withdrawal_blocked_before_changes_and_approved_with_history(sessions):
    now = utcnow()
    with sessions.begin() as db:
        brands, values = _many_offers(db, now)
        page = Page(unavailable_ids=[value.external_id for value in values])
        competitors.save_page(db, 'chimmed', page, brands, now + timedelta(minutes=1))
        assert page.incomplete == 'mass_negative_stock'
        assert db.scalar(select(func.count()).select_from(CompetitorOffer)) == 12
        issue = db.scalars(select(SupplierOfferChange).where(SupplierOfferChange.state == 'pending')).one()
        assert issue.kind == 'mass_withdrawal' and issue.details['count'] == 12
        stock_quality.resolve_issue(db, issue.id, True, 'admin', now + timedelta(minutes=2))
        assert db.scalar(select(func.count()).select_from(CompetitorOffer)) == 0
        assert db.scalar(select(func.count()).select_from(SupplierOfferChange).where(
            SupplierOfferChange.kind == 'withdrawn')) == 12


def test_mass_disappearance_blocked_and_cannot_apply_after_new_observation(sessions):
    now = utcnow()
    with sessions.begin() as db:
        brands, values = _many_offers(db, now)
        started = now + timedelta(minutes=1)
        competitors.save_page(db, 'chimmed', Page(offers=[values[0]]), brands, started)
        blocked: dict[str, str] = {}
        competitors.settle(db, started, ['chimmed'], started, blocked_sources=blocked)
        assert blocked == {'chimmed': 'empty_or_mass_disappearance'}
        assert db.scalar(select(func.count()).select_from(CompetitorOffer)) == 12
        issue = db.scalars(select(SupplierOfferChange).where(SupplierOfferChange.state == 'pending')).one()
        competitors.save_page(db, 'chimmed', Page(offers=[values[1]]), brands, started + timedelta(minutes=1))
        with pytest.raises(ValueError, match='изменился'):
            stock_quality.resolve_issue(db, issue.id, True, 'admin', started + timedelta(minutes=1))
        assert db.scalar(select(func.count()).select_from(CompetitorOffer)) == 12
        stock_quality.resolve_issue(db, issue.id, False, 'admin', started + timedelta(minutes=1))
        assert issue.state == 'rejected'


def test_feed_approval_does_not_restore_paused_web_observation(sessions):
    now = utcnow()
    with sessions.begin() as db:
        set_setting(db, 'competitor_stock', {**get_setting(db, 'competitor_stock'),
                    'sources': ['skygen'], 'paused_sources': ['skygen'], 'authorized_feed_sources': ['skygen']})
        product(db)
        brands = competitors.Brands(db)
        web, feed = offer('https://klad.skygen.com/catalog/web/'), offer('https://klad.skygen.com/catalog/feed/')
        web.external_id, feed.external_id = 'web', 'feed'
        competitors.save_page(db, 'skygen', Page(offers=[web]), brands, now)
        competitors.save_page(db, 'skygen', Page(offers=[feed]), brands, now, integration='authorized_feed')
        assert competitors.stock_sources(db) == [] and competitors.evidence_sources(db) == ['skygen']
        assert [row.external_id for row in db.scalars(competitors.fresh_offers(db, now))] == ['feed']
        competitors.settle(db, now + timedelta(minutes=1), ['skygen'], now + timedelta(minutes=1))
        assert [row.external_id for row in db.scalars(competitors.fresh_offers(db, now))] == ['feed']
        set_setting(db, 'competitor_stock', {**get_setting(db, 'competitor_stock'), 'authorized_feed_sources': []})
        assert list(db.scalars(competitors.fresh_offers(db, now))) == []


def test_history_migration_preserves_existing_offer_values_and_identity(engine, sessions):
    now = utcnow()
    with sessions.begin() as db:
        legacy = CompetitorOffer(source='chimmed', external_id='legacy', brand_name='Original',
                                 catalog_number='A', catalog_number_norm='a', name='Test', pack='1 g',
                                 quantity=7, price='25 000 ₽', url=competitors.CHIMMED, seen_at=now)
        db.add(legacy)
        db.flush()
        original_id = legacy.id
    migration_path = Path(__file__).resolve().parents[2] / 'alembic' / 'versions' / '0015_supplier_offer_history.py'
    spec = importlib.util.spec_from_file_location('supplier_history_migration', migration_path)
    assert spec and spec.loader
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    with engine.begin() as connection, Operations.context(MigrationContext.configure(connection)):
        migration.downgrade()
        assert 'supplier_offer_changes' not in sa.inspect(connection).get_table_names()
        migration.upgrade()
    with sessions() as db:
        row = db.get(CompetitorOffer, original_id)
        assert row and row.external_id == 'legacy' and row.quantity == row.last_quantity == 7
        assert row.price == '25 000 ₽' and row.price_amount is None and row.price_currency is None
        assert as_utc(row.last_quantity_at) == as_utc(row.price_at) == now
        assert db.scalar(select(func.count()).select_from(SupplierOfferChange)) == 0

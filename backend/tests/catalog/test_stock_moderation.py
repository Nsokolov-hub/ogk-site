from datetime import timedelta

from sqlalchemy import func, select

from app.catalog.models import Brand, CompetitorOffer, Packaging, Product
from app.catalog.stock_moderation import stage, stage_if_enabled
from app.core.config import settings
from app.core.db import utcnow


def add_offer(db, brand, external_id, article, *, name='Reference standard', confirmed=True, seen_at=None, cas=None):
    row = CompetitorOffer(source='chimmed', external_id=external_id, brand_name=brand.name, brand_id=brand.id,
                          catalog_number=article, catalog_number_norm=article.lower(), name=name,
                          pack='1 g', cas=cas, quantity=2, url='https://chimmed-new.ru/products/storage',
                          identity_confirmed=confirmed, seen_at=seen_at or utcnow())
    db.add(row)
    return row


def test_stage_preview_and_idempotent_creation_for_registered_manufacturer(sessions):
    with sessions.begin() as db:
        brand = Brand(name='Agilent', slug='agilent')
        db.add(brand)
        db.flush()
        add_offer(db, brand, '1', 'A1234', name='Test chromatography material')
        add_offer(db, brand, '2', 'B2345', confirmed=False)
        add_offer(db, brand, '3', 'C3456', seen_at=utcnow() - timedelta(days=2))
    with sessions.begin() as db:
        preview = stage(db)
        assert preview['created'] == 1 and preview['scanned'] == 1
        assert db.scalar(select(func.count()).select_from(Product)) == 0
        report = stage(db, apply=True)
        assert report['created'] == 1
        product = db.scalar(select(Product))
        assert product is not None
        assert product.status == 'moderation' and not product.supplier_stock and not product.indexable
        pack = db.scalar(select(Packaging))
        assert pack is not None and pack.product_id == product.id and pack.availability == 'on_order'
        assert stage(db, apply=True)['created'] == 0
        assert db.scalar(select(func.count()).select_from(Product)) == 1


def test_incompatible_source_cas_is_not_merged_or_published(sessions):
    with sessions.begin() as db:
        brand = Brand(name='Agilent', slug='agilent')
        db.add(brand)
        db.flush()
        add_offer(db, brand, '1', 'A1234', name='Caffeine standard', cas='58-08-2')
        add_offer(db, brand, '2', 'A1234', name='Benzoic acid standard', cas='65-85-0')
        report = stage(db, apply=True)
        assert report['conflicts'] == 1 and report['created'] == 0
        assert db.scalar(select(func.count()).select_from(Product)) == 0


def test_automatic_creation_is_disabled_until_configured(sessions, monkeypatch):
    monkeypatch.setattr(settings, 'competitor_auto_moderation_enabled', False)
    assert stage_if_enabled(sessions) is None

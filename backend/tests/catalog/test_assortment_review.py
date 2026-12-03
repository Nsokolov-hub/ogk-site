from sqlalchemy import func, select

from app.admin.models import AuditEntry
from app.admin.routes.products import editor
from app.catalog.assortment_review import IMPORT_SOURCE, Candidate, ingest
from app.catalog.models import Brand, CompetitorOffer, ControlledEntry, Packaging, Product

URL = 'https://chimmed-new.ru/products/catalog-sample'


def candidate(brand, article, name, pack=None, cas=None, url=URL):
    return Candidate('chimmed', url, brand, article, name, pack, cas)


def brands(db):
    rows = {slug: Brand(slug=slug, name=name) for slug, name in
            [('edqm', 'EDQM'), ('usp', 'USP'), ('sigma-aldrich', 'Sigma-Aldrich')]}
    db.add_all(rows.values())
    db.flush()
    return rows


def test_preview_then_apply_to_moderation_without_stock_or_public_listing(client, sessions):
    with sessions.begin() as db:
        brands(db)
        db.add(ControlledEntry(list_name='pp681', name='Oxcarbazepine', cas=['28721-07-5'], names=[]))
    records = [Candidate('algimed', 'https://algimed.ru/news/standards/', 'edqm', 'Y0001897', 'Terlipressin CRS'),
               candidate('EDQM', 'Y0001897-5MG', 'Oxcarbazepine CRS', '5 mg', '28721-07-5'),
               candidate('European Pharmacopoeia', 'Y0001897-10MG', 'Окскарбазепин', '10 мг', '28721-07-5'),
               candidate('United States Pharmacopeia', 'C090320', 'Sodium Reference Standard', '1 vial')]
    with sessions.begin() as db:
        planned = ingest(db, records)
        assert planned['created'] == 2 and planned['applied'] is False
        assert db.scalar(select(func.count()).select_from(Product)) == 0
        assert db.scalar(select(func.count()).select_from(AuditEntry)) == 0
    with sessions.begin() as db:
        applied = ingest(db, records, apply=True)
        assert applied['created'] == 2 and applied['applied'] is True
        assert applied['brands']['edqm']['created'] == 1 and applied['brands']['usp']['created'] == 1
    with sessions.begin() as db:
        card = db.scalar(select(Product).where(Product.catalog_number == 'Y0001897'))
        assert card is not None
        assert card.status == 'moderation' and card.published_at is None and not card.indexable
        assert not card.supplier_stock and card.availability == 'on_order' and card.source == IMPORT_SOURCE
        assert card.name_en == 'Oxcarbazepine CRS' and card.source_name == 'Окскарбазепин'
        assert card.controlled == 'pp681' and card.controlled_state == 'auto'
        packs = db.scalars(select(Packaging).where(Packaging.product_id == card.id)).all()
        assert {p.catalog_number for p in packs} == {'Y0001897-5MG', 'Y0001897-10MG'}
        assert all(p.availability == 'on_order' for p in packs)
        assert db.scalar(select(func.count()).select_from(CompetitorOffer)) == 0
        assert URL not in str(card.seo) and URL not in str(card.attributes)
        evidence = db.scalar(select(AuditEntry).where(AuditEntry.entity_id == card.id))
        assert evidence is not None and {row['url'] for row in evidence.before['sources']} == {
            URL, 'https://algimed.ru/news/standards/',
        } and evidence.after is None
        assert any(row['name'] == 'Окскарбазепин' and row['sourceName'] == 'Химмед'
                   for row in editor(db, card)['assortmentEvidence'])
        second = ingest(db, records, apply=True)
        assert second['created'] == 0 and second['existing'] == 2
    for row in applied['items']:
        assert client.get(f"/api/v1/public/products/{row['productSlug']}").status_code == 404


def test_conflicts_before_creating_cards_and_existing_variants_are_preserved(sessions):
    with sessions.begin() as db:
        directory = brands(db)
        legacy = Product(brand_id=directory['sigma-aldrich'].id, catalog_number='S0001',
                         catalog_number_norm='s0001', slug='legacy-sigma', name_en='Legacy name', status='archived')
        usp = Product(brand_id=directory['usp'].id, catalog_number='1235831', catalog_number_norm='1235831',
                      slug='usp-1235831', name_en='Enoxaparin', status='published')
        db.add_all([legacy, usp])
        db.flush()
        db.add(Packaging(product_id=legacy.id, key='one-gram', label_ru='1 г', label_en='1 g',
                         catalog_number='SKU458-1G', catalog_number_norm='sku4581g'))
    records = [candidate('Sigma', 'SKU458-1G', 'Sodium legacy product', '1 g'),
               candidate('Sigma-Aldrich', '1235831-1AMP', 'Enoxaparin', '1 ampoule'),
               candidate('Sigma-Aldrich', 'SC001', 'Enoxaparin, USP Reference Standard'),
               candidate('Sigma', 'S001-1G', 'Sodium Product', '20 g'),
               candidate('EDQM', 'X055000', 'Caffeine CRS', None, '58-08-2'),
               candidate('EDQM', 'X055000', 'Benzoic acid CRS', None, '65-85-0'),
               candidate('Merck (Millipore, Sigma-Aldrich, Supelco)', 'M777', 'Sodium Product'),
               candidate('USP', '1255500', 'USP–NF Online subscription'),
               candidate('USP', 'U000', 'Napropamide', url='https://supplier.example/items/u000')]
    with sessions.begin() as db:
        result = ingest(db, records, apply=True)
        assert result['created'] == 0 and result['existing'] == 1
        assert result['conflicts'] == 4 and result['skipped'] == 2 and result['invalid'] == 1
        assert {item['reason'] for item in result['items'] if item['result'] == 'conflicts'} == {
            'manufacturer_channel_conflict', 'source_cas_conflict', 'packaging_size_conflict',
        }
        match = next(item for item in result['items'] if item['result'] == 'existing')
        assert match['productId'] == legacy.id and match['status'] == 'archived'
        assert db.get(Product, legacy.id).name_en == 'Legacy name'
        assert db.scalar(select(func.count()).select_from(AuditEntry)) == 0


def test_new_cards_and_evidence_share_the_callers_transaction(sessions):
    with sessions.begin() as db:
        brands(db)
    with sessions() as db:
        result = ingest(db, [candidate('Sigma', 'T2761-25G', 'Sodium citrate', '25 g')], apply=True)
        assert result['created'] == 1
        db.rollback()
    with sessions() as db:
        for model in (Product, Packaging, AuditEntry):
            assert db.scalar(select(func.count()).select_from(model)) == 0


def test_distinct_cas_allows_cross_brand_number_and_missing_sku_is_reported(sessions):
    with sessions.begin() as db:
        directory = brands(db)
        existing = Product(brand_id=directory['sigma-aldrich'].id, catalog_number='1234567',
                           catalog_number_norm='1234567', slug='sigma-1234567', name_en='Caffeine',
                           cas='58-08-2', status='published')
        db.add(existing)
    records = [candidate('USP', '1234567', 'Benzoic acid USP Reference Standard', '5 mg', '65-85-0'),
               candidate('Sigma', '1234567-10MG', 'Caffeine', '10 mg', '58-08-2')]
    with sessions.begin() as db:
        report = ingest(db, records, apply=True)
        assert report['created'] == 1 and report['brands']['usp']['created'] == 1
        exception = next(item for item in report['items'] if item['result'] == 'conflicts')
        assert exception['reason'] == 'existing_missing_packaging'
        assert exception['packagingSkus'] == ['1234567-10MG'] and exception['productId'] == existing.id
        assert db.get(Product, existing.id).status == 'published'
        assert db.scalar(select(func.count()).select_from(Packaging).where(Packaging.product_id == existing.id)) == 0

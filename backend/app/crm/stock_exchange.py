"""Validate the identity of stock rows selected by a CRM catalogue manager."""

import re
from decimal import Decimal
from typing import Any
from urllib.parse import urlsplit

from sqlalchemy import or_, select, text
from sqlalchemy.orm import Session

from app.admin.audit import record
from app.catalog import competitors, controlled
from app.catalog.assortment_review import _CHANNEL_LABEL, target_brand
from app.catalog.business_oct31 import REMOVED_CATEGORIES, not_sold
from app.catalog.cas_pages import stand_in
from app.catalog.identity import public_packagings, verified_identity
from app.catalog.importer.rules import card_type_for, category_for
from app.catalog.models import Brand, Category, CompetitorOffer, Packaging, Product, ProductCategory
from app.catalog.normalize import (
    UNITS,
    Pack,
    brand_key,
    clean_spaces,
    compact,
    parse_cas,
    parse_pack,
    split_pack_suffix,
)
from app.catalog.service import refresh_card, set_primary_category, unique_product_slug
from app.catalog.settings import get_setting
from app.catalog.stock_availability import own_stock, public_products
from app.core.db import utcnow
from app.core.errors import DomainError

KIND = 'stock.product_imported'
ARTICLE = re.compile(r'[A-Za-z0-9][A-Za-z0-9 ._+/&()\-]{0,149}')
_ID = re.compile(r'[A-Za-z0-9_-]{1,36}')
_IMPORT_LOCK = 79043021189604  # Also used by the supplier assortment import.


def _failure(reason: str) -> dict[str, Any]:
    return {'reason': reason}


def _pack_value(pack: Pack | None) -> bool:
    return bool(pack and pack.amount is not None and 0 < pack.amount < 10**12 and pack.unit in UNITS
                and pack.amount == pack.amount.quantize(Decimal('0.000001')) and len(pack.label_ru) <= 100)


def _article(value: str) -> bool:
    return bool(ARTICLE.fullmatch(value) and any(char.isdigit() for char in value))


def row_key(mode: str, value: str) -> tuple[str, ...] | None:
    parts = tuple(value.split(':'))
    return parts if len(parts) == {'catalog': 2, 'review': 1}.get(mode) and all(_ID.fullmatch(p) for p in parts) else None


def _packaging_size(packaging: Packaging) -> Pack | None:
    labels = [value for label in (packaging.label_ru, packaging.label_en)
              if (value := parse_pack(label)) and _pack_value(value)]
    if not labels or len({competitors._pack_size(value.label_en) or value.key for value in labels}) > 1:
        return None
    pack = labels[0]
    if packaging.amount is not None and pack.amount != packaging.amount or packaging.unit and pack.unit != packaging.unit:
        return None
    return pack


def lock(db: Session) -> None:
    if db.get_bind().dialect.name == 'postgresql':
        db.execute(text('SELECT pg_advisory_xact_lock(:key)'), {'key': _IMPORT_LOCK})


def _existing(db: Session, brand: Brand, base: str, article: str, *, lock_product: bool = False) -> list[Product]:
    numbers = {compact(base), compact(article)}
    packed = select(Packaging.product_id).where(Packaging.catalog_number_norm.in_(numbers))
    query = select(Product).where(Product.brand_id == brand.id,
                                  or_(Product.catalog_number_norm.in_(numbers), Product.id.in_(packed)))
    if lock_product:
        query = query.order_by(Product.id).with_for_update().execution_options(populate_existing=True)
    return list(db.scalars(query))


def _is_channel_alias(product: Product) -> bool:
    identity = verified_identity(product)
    return bool(identity and identity['canonicalProductId'] != product.id)


class Exchange:
    def __init__(self, db: Session) -> None:
        self.db = db
        self.brands = competitors.Brands(db)
        self.register = controlled.Register.load(db)
        self.hidden = set(get_setting(db, 'hidden_categories') or ()) | set(REMOVED_CATEGORIES)

    def _hidden(self, path: str) -> bool:
        return any(path == hidden or path.startswith(hidden + '/') for hidden in self.hidden)

    def _channel_conflict(self, brand: Brand, base: str, sku: str | None, name: str, cas: str | None) -> bool:
        slug = target_brand(brand.slug) or target_brand(brand.name)
        if slug not in ('edqm', 'usp', 'sigma-aldrich'):
            return False
        if slug == 'sigma-aldrich' and _CHANNEL_LABEL.search(name):
            return True
        others = ('edqm', 'usp') if slug == 'sigma-aldrich' else ('sigma-aldrich', 'sigma')
        numbers = {compact(base), compact(sku)} - {''}
        pack_products = select(Packaging.product_id).where(Packaging.catalog_number_norm.in_(numbers))
        peer_matches = self.db.scalars(select(Product).join(Brand).where(
            Brand.slug.in_(others), or_(Product.catalog_number_norm.in_(numbers), Product.id.in_(pack_products))))
        for peer in peer_matches:
            peer_cas = {value for raw in [peer.cas, *(peer.alt_cas or [])] if (value := parse_cas(raw)[0])}
            if verified_identity(peer) or not cas or not peer_cas or cas in peer_cas:
                return True
        return False

    def _identity(self, *, brand: Brand, article: str, name: str, cas: str | None, pack: Pack,
                  product: Product | None, packaging: Packaging | None, sku: str | None) -> dict[str, Any]:
        assert pack.amount is not None
        base = clean_spaces(product.catalog_number if product else article)
        if not ARTICLE.fullmatch(base) or sku and not ARTICLE.fullmatch(clean_spaces(sku)):
            return _failure('Нет подтверждённого артикула производителя')
        source_name = name
        has_manual_title = bool(product and not stand_in(product.name_ru or product.name_en, brand.name, compact(base)))
        name = clean_spaces((product.name_ru or product.name_en) if product and has_manual_title else name)
        category = category_for(brand.name, name)
        names = {name, source_name}
        if any(not_sold(brand_key(brand.name), number, title)
               for number in {compact(base), compact(sku)} for title in names):
            return _failure('Товар исключён из ассортимента')
        categories = {selected for title in names if (selected := category_for(brand.name, title))}
        if product:
            categories.update(self.db.scalars(select(Category.path).join(ProductCategory)
                                              .where(ProductCategory.product_id == product.id)))
        if any(self._hidden(path) for path in categories):
            return _failure('Товар относится к закрытому разделу сайта')
        known_cas, bad_cas = parse_cas(product.cas if product else None)
        if bad_cas:
            return _failure('Проверьте CAS существующей карточки')
        product_cases = {known_cas, cas, *(product.alt_cas or [] if product else [])} - {None}
        if (product and (product.controlled or product.discontinued or product.status not in ('published', 'draft', 'moderation'))
                or any(self.register.match(name, value, [source_name, *(product.synonyms or [] if product else [])])
                       for value in product_cases or {None})):
            return _failure('Подконтрольная, архивная или снятая с продажи карточка')
        if len(name) < 3 or len(name) > 250 or stand_in(name, brand.name, compact(base)):
            return _failure('Нужно подтвердить название товара')
        # Already published, correctly linked cards can be moved without relabeling the manufacturer. A new
        # or draft product needs to clear any overlapping channel SKU before it becomes public.
        if (not product or product.status != 'published') and self._channel_conflict(
                brand, base, sku, source_name, known_cas or cas):
            return _failure('Артикул требует проверки производителя и канала поставки')
        if product and product.status == 'published' and not self.db.scalar(select(Product.id).where(
                Product.id == product.id, public_products(self.db))):
            return _failure('Карточка скрыта на сайте')
        return {'brand_id': brand.id, 'manufacturer': brand.name, 'crm_manufacturer_id': brand.crm_manufacturer_id,
                'article': base, 'identity': compact(base), 'name': name, 'cas': known_cas or cas,
                'purity': product.purity if product else None,
                'product_id': product.id if product else None, 'crm_product_id': product.crm_product_id if product else None,
                'published': bool(product and product.status == 'published'), 'category': category,
                'packaging_id': packaging.id if packaging else None,
                'pack': {'key': pack.key, 'amount': format(pack.amount, 'f'), 'unit': pack.unit, 'label': pack.label_ru,
                         'article': sku}}

    def catalog(self, product: Product, packaging: Packaging, brand: Brand, *, recheck_stock: bool = False) -> dict[str, Any]:
        if brand.merged_into_id or _is_channel_alias(product):
            return _failure('Требуется выбор основной карточки производителя')
        if product.status != 'published' or packaging.product_id != product.id or not public_packagings(product, [packaging]):
            return _failure('Фасовка недоступна на сайте')
        pack = _packaging_size(packaging)
        if not pack:
            return _failure('Нет однозначной фасовки для переноса в CRM')
        if recheck_stock:
            choices = public_packagings(product, list(self.db.scalars(select(Packaging).where(
                Packaging.product_id == product.id))))
            if not own_stock(product, packaging, choices) and not self.db.scalar(
                    competitors.fresh_offers(self.db).with_only_columns(CompetitorOffer.id)
                    .where(CompetitorOffer.product_id == product.id, CompetitorOffer.packaging_id == packaging.id)
                    .limit(1)):
                return _failure('Наличие выбранной фасовки больше не подтверждено')
        return self._identity(brand=brand, article=product.catalog_number, name=product.name_ru or product.name_en,
                              cas=product.cas, pack=pack, product=product, packaging=packaging,
                              sku=packaging.catalog_number)

    def offer(self, offer: CompetitorOffer, *, lock_product: bool = False) -> dict[str, Any]:
        if offer.identity_confirmed is False:
            return _failure('Источник сохранил неоднозначную позицию. Нужна ручная проверка поставщика')
        brand_id = self.brands.find(offer.brand_name)
        brand = self.db.get(Brand, brand_id) if brand_id else None
        if brand is None or offer.brand_id not in (None, brand.id):
            return _failure('Нужно подтвердить производителя в справочнике')
        number, name = clean_spaces(offer.catalog_number), clean_spaces(offer.name)
        if not _article(number):
            return _failure('Нет подтверждённого артикула производителя')
        origin = competitors.META.get(offer.source, {}).get('origin')
        try:
            url = urlsplit(offer.url)
        except ValueError:
            return _failure('Не подтверждён адрес позиции у поставщика')
        if not origin or f'{url.scheme}://{url.netloc}' != origin or url.username or url.password:
            return _failure('Не подтверждён адрес позиции у поставщика')
        cas, invalid = parse_cas(offer.cas)
        if invalid:
            return _failure('Проверьте CAS у поставщика')
        measured = parse_pack(offer.pack)
        base, suffix = split_pack_suffix(number, None)
        if suffix and measured and competitors._pack_size(measured.label_en) != competitors._pack_size(suffix.label_en):
            return _failure('Артикул и указанная фасовка противоречат друг другу')
        if not suffix:
            base, suffix = split_pack_suffix(number, measured)
        pack = suffix or measured
        if not pack or not _pack_value(pack) or not compact(base):
            return _failure('Нет подтверждённой фасовки')
        sku = number if compact(base) != compact(number) else None
        hits = _existing(self.db, brand, base, number, lock_product=lock_product)
        if len(hits) > 1:
            return _failure('Артикул соответствует нескольким карточкам сайта')
        product = hits[0] if hits else None
        packaging = None
        if product:
            if offer.product_id not in (None, product.id) or _is_channel_alias(product):
                return _failure('Требуется выбор основной карточки производителя')
            old_cas = {value for value in (product.cas, *(product.alt_cas or [])) if value}
            if cas and old_cas and cas not in old_cas:
                return _failure('CAS расходится с существующей карточкой')
            query = select(Packaging).where(Packaging.product_id == product.id).order_by(Packaging.id)
            if lock_product:
                query = query.with_for_update().execution_options(populate_existing=True)
            choices = list(self.db.scalars(query))
            same_size = competitors._pack_size(pack.label_en) or pack.key
            matches = []
            for row in choices:
                size = _packaging_size(row)
                dimensions = (competitors._pack_size(size.label_en) or size.key) if size else None
                if dimensions == same_size or row.key == pack.key or sku and compact(row.catalog_number) == compact(sku):
                    if dimensions != same_size or sku and row.catalog_number and compact(row.catalog_number) != compact(sku):
                        return _failure('Новая фасовка расходится с существующей')
                    matches.append(row)
            if len(matches) > 1 or (matches and not public_packagings(product, matches)):
                return _failure('Новая фасовка расходится с существующей')
            packaging = matches[0] if matches else None
            reviewed = verified_identity(product)
            if not packaging and (reviewed and reviewed.get('verifiedPackagingId') or offer.packaging_id):
                return _failure('Нужно подтвердить разрешённую фасовку карточки')
        if offer.product_id and not product or offer.packaging_id and (not packaging or offer.packaging_id != packaging.id):
            return _failure('Связь фасовки с карточкой требует проверки')
        if offer.identity_confirmed is None and (not product or product.status != 'published' or not packaging):
            return _failure('Нужно обновить данные позиции у поставщика перед публикацией')
        return self._identity(brand=brand, article=base, name=name, cas=cas, pack=pack,
                              product=product, packaging=packaging, sku=sku)


def fingerprint(candidate: dict[str, Any]) -> list[Any]:
    """The selected identity can remain valid when another manager has already linked its card or pack."""
    return [candidate.get('brand_id'), candidate.get('identity'), candidate.get('cas'),
            candidate.get('pack', {}).get('key'), candidate.get('pack', {}).get('article')]


def publish(db: Session, data: dict[str, Any]) -> dict[str, Any]:
    """Apply a catalogue manager's explicit approval, using the current source identity and existing safeguards."""
    crm_id, rows = data.get('crm_product_id'), data.get('rows')
    if not isinstance(crm_id, str) or not _ID.fullmatch(crm_id) or not isinstance(rows, list) or not 1 <= len(rows) <= 200:
        raise DomainError('STOCK_IMPORT_INVALID', 'Некорректный пакет карточки CRM', 422)
    exchange, candidates = Exchange(db), []
    offers: dict[str, tuple[CompetitorOffer, dict[str, Any]]] = {}
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get('mode'), str) or not isinstance(row.get('id'), str):
            raise DomainError('STOCK_IMPORT_INVALID', 'Некорректная строка импорта', 422)
        key = row_key(row['mode'], row['id'])
        if key is None:
            raise DomainError('STOCK_IMPORT_INVALID', 'Некорректный идентификатор строки импорта', 422)
        offer = db.get(CompetitorOffer, key[0], with_for_update=True) if row['mode'] == 'review' else None
        if offer is not None:
            identity = exchange.offer(offer, lock_product=True)
        elif row['mode'] == 'catalog':
            product_id, pack_id = key
            product = db.get(Product, product_id, with_for_update=True)
            pack = db.get(Packaging, pack_id, with_for_update=True)
            brand = db.get(Brand, product.brand_id) if product else None
            identity = exchange.catalog(product, pack, brand, recheck_stock=True) if brand and product and pack else {}
        else:
            identity = {}
        current = fingerprint(identity)
        expected = row.get('identity')
        if not identity or identity.get('reason') or not isinstance(expected, list) or current != expected:
            raise DomainError('STOCK_IMPORT_CHANGED',
                              identity.get('reason') or 'Идентификаторы товара изменились после проверки', 422)
        candidates.append(identity)
        if offer:
            offers[offer.id] = (offer, identity)
    first = candidates[0]
    if len({(c['brand_id'], c['identity']) for c in candidates}) != 1 or len({c['cas'] for c in candidates if c['cas']}) > 1:
        raise DomainError('STOCK_IMPORT_CONFLICT', 'Позиции не относятся к одной карточке', 422)
    existing = {str(c['product_id']) for c in candidates if c['product_id']}
    if len(existing) > 1:
        raise DomainError('STOCK_IMPORT_CONFLICT', 'Позиции относятся к нескольким карточкам сайта', 422)
    packs_in_batch: dict[str, tuple[set[str], set[str]]] = {}
    for candidate in candidates:
        raw = candidate['pack']
        articles, identifiers = packs_in_batch.setdefault(raw['key'], (set(), set()))
        if raw['article']:
            articles.add(compact(raw['article']))
        if candidate['packaging_id']:
            identifiers.add(candidate['packaging_id'])
    if any(len(articles) > 1 or len(ids) > 1 for articles, ids in packs_in_batch.values()):
        raise DomainError('STOCK_IMPORT_CONFLICT', 'Разные артикулы для одной фасовки', 422)

    product = db.scalar(select(Product).where(Product.id.in_(existing)).with_for_update()
                        .execution_options(populate_existing=True)) if existing else None
    if existing and product is None:
        raise DomainError('STOCK_IMPORT_CHANGED', 'Карточка больше не доступна', 422)
    if product and product.crm_product_id not in (None, crm_id) or db.scalar(select(Product.id).where(
            Product.crm_product_id == crm_id, Product.id != (product.id if product else ''))):
        raise DomainError('STOCK_IMPORT_CONFLICT', 'Карточка уже связана с другой позицией CRM', 422)
    created = product is None
    changed = created
    if product is None:
        merchant = db.get(Brand, first['brand_id'])
        if merchant is None:
            raise DomainError('STOCK_IMPORT_CHANGED', 'Производитель изменился', 422)
        name = first['name']
        product = Product(brand_id=merchant.id, catalog_number=first['article'], catalog_number_norm=first['identity'],
                          name_en=name, name_ru=name if re.search(r'[а-яё]', name, re.I) else None,
                          slug=unique_product_slug(db, merchant.slug, first['article'], name), status='published',
                          availability='on_order', published_at=utcnow(), source='crm:stock-import', crm_product_id=crm_id,
                          cas=next((c['cas'] for c in candidates if c['cas']), None), card_type=card_type_for(first['category']))
        db.add(product)
        db.flush()
        category = db.scalar(select(Category).where(Category.path == first['category'])) if first['category'] else None
        if category:
            set_primary_category(db, product.id, category.id)
    elif product.status not in ('published', 'draft', 'moderation') or product.discontinued or product.controlled:
        raise DomainError('STOCK_IMPORT_CHANGED', 'Продажа карточки приостановлена', 422)
    else:
        if product.crm_product_id != crm_id:
            product.crm_product_id = crm_id
            changed = True
        if product.status != 'published':
            product.status, product.published_at = 'published', product.published_at or utcnow()
            changed = True

    packs = {pack.key: pack for pack in db.scalars(select(Packaging).where(Packaging.product_id == product.id))}
    by_id = {pack.id: pack for pack in packs.values()}
    resolved = {}
    for candidate in candidates:
        raw = candidate['pack']
        pack = by_id.get(candidate['packaging_id']) or packs.get(raw['key'])
        if pack is None:
            parsed = parse_pack(raw['label'])
            assert parsed is not None
            pack = Packaging(product_id=product.id, key=parsed.key, position=len(packs), amount=parsed.amount,
                             unit=parsed.unit, label_ru=parsed.label_ru, label_en=parsed.label_en,
                             catalog_number=raw['article'], catalog_number_norm=compact(raw['article']) or None,
                             availability='on_order')
            db.add(pack)
            packs[pack.key] = pack
            changed = True
        elif raw['article'] and pack.catalog_number and compact(pack.catalog_number) != compact(raw['article']):
            raise DomainError('STOCK_IMPORT_CONFLICT', 'Разные артикулы для одной фасовки', 422)
        resolved[raw['key']] = pack
    db.flush()
    for offer, candidate in offers.values():
        offered = resolved[candidate['pack']['key']]
        if (offer.product_id, offer.packaging_id, offer.brand_id) != (product.id, offered.id, product.brand_id):
            offer.product_id, offer.packaging_id, offer.brand_id = product.id, offered.id, product.brand_id
            changed = True
    if not changed:
        return {'site_product_id': product.id}
    db.flush()
    if not created:
        product.version += 1
    refresh_card(db, product)
    competitors._refresh_flags(db, utcnow(), {product.id})
    record(db, None, 'product', product.id, 'crm_stock_import', 'Карточка подтверждена менеджером CRM',
           before={'offers': list(offers), 'crm_product_id': crm_id})
    return {'site_product_id': product.id}

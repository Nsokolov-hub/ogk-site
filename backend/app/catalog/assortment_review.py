"""Create unpublished product cards from public supplier assortment evidence."""

import re
from collections import defaultdict
from collections.abc import Iterable
from contextlib import nullcontext
from dataclasses import asdict, dataclass
from itertools import batched
from typing import Any
from urllib.parse import urlsplit

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.admin.audit import record
from app.admin.models import AuditEntry
from app.catalog import controlled
from app.catalog.business_oct31 import not_sold
from app.catalog.competitors import META, Brands, _pack_size
from app.catalog.identity import verified_identity
from app.catalog.importer.rules import card_type_for, category_for
from app.catalog.models import Brand, Category, Packaging, Product
from app.catalog.normalize import (
    Pack,
    brand_key,
    cas_or_none,
    clean_spaces,
    compact,
    parse_cas,
    parse_packs,
    split_pack_suffix,
)
from app.catalog.service import refresh_card, set_primary_category, unique_product_slug
from app.catalog.settings import get_setting

IMPORT_SOURCE = 'import:supplier-assortment'
AUDIT_ACTION = 'assortment_review'
TARGET_ALIASES = {
    'edqm': ('EDQM', 'EDQM CRS', 'European Pharmacopoeia', 'European Directorate for the Quality of Medicines',
             'European Directorate for the Quality of Medicines & HealthCare', 'European Pharmacopoeia (EDQM)',
             'Европейская фармакопея'),
    'usp': ('USP', 'USP RS', 'United States Pharmacopeia', 'United States Pharmacopeial Convention',
            'United States Pharmacopeia (USP)', 'US Pharmacopeia', 'Фармакопея США'),
    'sigma-aldrich': ('Sigma-Aldrich', 'Sigma', 'Sigma-Aldrich (Merck)', 'Merck Sigma-Aldrich', 'Сигма-Олдрич'),
}
_TARGETS = {brand_key(alias): slug for slug, aliases in TARGET_ALIASES.items() for alias in aliases}
_CYRILLIC = re.compile(r'[а-яё]', re.I)
_ARTICLE = re.compile(r'[0-9A-Za-z][0-9A-Za-z ._+/&()-]{0,149}')
_CHANNEL_LABEL = re.compile(
    r'\b(?:USP\s+Reference\s+Standard|United\s+States\s+Pharmacopeia(?:l Convention)?|EDQM|'
    r'European\s+Pharmacopoeia\s+(?:Reference\s+Standard|CRS)|стандартн\w*\s+образец\s+USP)\b', re.I)
_LOCK = 79043021189604  # PostgreSQL transaction lock for this import, independent of the stock crawler.


@dataclass(frozen=True)
class Candidate:
    source: str
    url: str
    brand: str
    article: str
    name: str
    pack: str | None = None
    cas: str | None = None


@dataclass(frozen=True)
class Observation:
    evidence: Candidate
    article: str
    packs: tuple[Pack, ...]
    cas: str | None
    invalid_cas: bool


def target_brand(value: str) -> str | None:
    """Only a manufacturer label can identify a target brand."""
    return _TARGETS.get(brand_key(value))


def _origin_matches(evidence: Candidate) -> bool:
    if len(evidence.url) > 500 or re.search(r'[\s\\]', evidence.url):
        return False
    try:
        url = urlsplit(evidence.url)
    except ValueError:
        return False
    origin = META.get(evidence.source, {}).get('origin')
    return bool(origin and f'{url.scheme}://{url.netloc}' == origin and not url.username and not url.password)


def _pack_agreement(article: str, supplied: list[Pack]) -> tuple[str, tuple[Pack, ...]] | None:
    base, suffix = split_pack_suffix(article, None)
    amounts = [pack.amount for pack in (*supplied, suffix) if pack is not None and pack.amount is not None]
    if any(not 0 < amount < 10 ** 12 or amount != round(amount, 6) for amount in amounts):
        return None
    if base != article and suffix:
        measured = [pack for pack in supplied if pack.unit is not None]
        if len(supplied) > 1 or measured and _pack_size(measured[0].label_en) != _pack_size(suffix.label_en):
            return None
        return base, (suffix,)
    if len(supplied) == 1:
        base, _ = split_pack_suffix(article, supplied[0])
    return base, tuple(supplied)


def _evidence(db: Session, target_ids: set[str], norms: set[str]) -> dict[str, dict[str, Product]]:
    """Each lookup uses the indexed article column, including the SKU of a fixed packaging."""
    found: dict[str, dict[str, Product]] = defaultdict(dict)
    for numbers in batched(sorted(norms), 400, strict=False):
        products = select(Product).where(Product.brand_id.in_(target_ids), Product.catalog_number_norm.in_(numbers))
        for product in db.scalars(products):
            found[product.catalog_number_norm][product.id] = product
        packs = (select(Packaging.catalog_number_norm, Product).join(Product, Product.id == Packaging.product_id)
                 .where(Product.brand_id.in_(target_ids), Packaging.catalog_number_norm.in_(numbers)))
        for norm, product in db.execute(packs):
            if norm is not None:
                found[norm][product.id] = product
    return found


def _packagings(observations: list[Observation]) -> dict[str, tuple[Pack, str | None]] | None:
    packs: dict[str, tuple[Pack, str | None]] = {}
    for item in observations:
        sku = item.evidence.article if item.article != item.evidence.article else None
        for pack in item.packs:
            previous = packs.get(pack.key)
            if previous and sku and previous[1] and compact(previous[1]) != compact(sku):
                return None
            if previous is None or sku and not previous[1]:
                packs[pack.key] = pack, sku
    return packs


def _catalog_cas(product: Product) -> set[str]:
    return {cas for value in (product.cas, *(product.alt_cas or [])) if (cas := cas_or_none(value))}


def _same_or_uncertain_cas(ours: set[str], theirs: set[str]) -> bool:
    return not ours or not theirs or bool(ours & theirs)


def source_evidence(db: Session, product: Product) -> list[dict[str, Any]]:
    """The product editor can show the evidence without copying source text onto the storefront."""
    if product.source != IMPORT_SOURCE:
        return []
    evidence = db.scalar(select(AuditEntry.before).where(AuditEntry.entity == 'product',
                         AuditEntry.entity_id == product.id, AuditEntry.action == AUDIT_ACTION)
                         .order_by(AuditEntry.id.desc()).limit(1))
    return [{**item, 'sourceName': META[item['source']]['name']} for item in evidence.get('sources', [])
            if item['source'] in META] if isinstance(evidence, dict) else []


def _create(db: Session, brand: Brand, article: str, observations: list[Observation], cas: str | None,
            packs: dict[str, tuple[Pack, str | None]], categories: dict[str, str], register: controlled.Register,
            weights: dict[str, int], threshold: int) -> Product:
    names = [item.evidence.name for item in observations]
    supported_names = [item.evidence.name for item in observations if item.cas == cas] if cas else names
    source_name = next((name for name in supported_names if _CYRILLIC.search(name)), None)
    name_en = next((name for name in supported_names if not _CYRILLIC.search(name)), f'{brand.name} {article}')
    category = category_for(TARGET_ALIASES.get(brand.slug, (brand.name,))[0], source_name or name_en)
    listed, state = controlled.apply(register, name=name_en, cas=cas, synonyms=names, current=None, state=None)
    product = Product(brand_id=brand.id, catalog_number=article, catalog_number_norm=compact(article),
                      slug=unique_product_slug(db, brand.slug, article, name_en), name_en=name_en,
                      source_name=source_name, cas=cas, status='moderation', availability='on_order',
                      card_type=card_type_for(category), source=IMPORT_SOURCE, controlled=listed,
                      controlled_state=state)
    db.add(product)
    db.flush()
    for position, (pack, sku) in enumerate(packs.values()):
        db.add(Packaging(product_id=product.id, position=position, key=pack.key, amount=pack.amount,
                         unit=pack.unit, label_ru=pack.label_ru, label_en=pack.label_en, catalog_number=sku,
                         catalog_number_norm=compact(sku) if sku else None))
    if category_id := categories.get(category or ''):
        set_primary_category(db, product.id, category_id)
    db.flush()
    refresh_card(db, product, weights=weights, threshold=threshold)
    record(db, None, 'product', product.id, AUDIT_ACTION,
           f'Карточка поставлена на модерацию. Источник: {observations[0].evidence.url}',
           before={'sources': [asdict(item.evidence) for item in observations]})
    return product


def ingest(db: Session, records: Iterable[Candidate], *, apply: bool = False,
           all_registered: bool = False) -> dict[str, Any]:
    """Plan or insert missing cards without modifying existing catalog records or supplier stock evidence."""
    postgres = db.get_bind().dialect.name == 'postgresql'
    if apply and postgres:
        db.execute(select(func.pg_advisory_xact_lock(_LOCK)))
    query = select(Brand).where(Brand.merged_into_id.is_(None))
    if not all_registered:
        query = query.where(Brand.slug.in_(TARGET_ALIASES))
    brands = {brand.slug: brand for brand in db.scalars(query)}
    by_id = {brand.id: brand.slug for brand in brands.values()}
    aliases = Brands(db)
    outcomes = ('created', 'existing', 'conflicts', 'skipped', 'invalid')
    counts = dict.fromkeys(outcomes, 0)
    per_brand = {slug: dict.fromkeys(outcomes, 0) for slug in sorted(set(TARGET_ALIASES) | set(brands))}
    results: list[dict[str, Any]] = []

    def report(outcome: str, slug: str | None, article: str, reason: str, **fields: Any) -> None:
        counts[outcome] += 1
        if slug:
            per_brand[slug][outcome] += 1
        results.append({'result': outcome, 'brand': slug, 'article': article, 'reason': reason, **fields})

    groups: dict[tuple[str, str], list[Observation]] = defaultdict(list)
    input_count = 0
    for row in records:
        input_count += 1
        alias_id = aliases.find(row.brand)
        slug = target_brand(row.brand) or by_id.get(alias_id or '')
        article, name, pack = clean_spaces(row.article), clean_spaces(row.name), clean_spaces(row.pack)
        fields = {'source': row.source, 'url': row.url}
        if not slug:
            report('skipped', None, article, 'brand_out_of_scope', **fields)
            continue
        brand = brands.get(slug)
        if not brand or alias_id and alias_id != brand.id:
            report('conflicts', slug, article, 'manufacturer_directory_conflict', **fields)
            continue
        placeholders = {compact(article), compact(row.brand), compact(row.brand + article)}
        if (not _origin_matches(row) or not _ARTICLE.fullmatch(article) or not name or compact(name) in placeholders
                or len(name) > 500 or len(pack) > 120):
            report('invalid', slug, article, 'identity_or_source_invalid', **fields)
            continue
        identity = _pack_agreement(article, parse_packs(pack))
        if identity is None:
            report('conflicts', slug, article, 'packaging_size_conflict', **fields)
            continue
        base, observed_packs = identity
        if any(not_sold(brand_key(spelling), number, name)
               for spelling in {row.brand, brand.name, *TARGET_ALIASES.get(slug, ())}
               for number in {compact(article), compact(base)}):
            report('skipped', slug, article, 'not_sold', **fields)
            continue
        raw_cas = str(row.cas) if row.cas is not None else None
        cas, invalid = parse_cas(raw_cas)
        normalized = Candidate(row.source, row.url, row.brand, article, name, pack or None, raw_cas)
        groups[(slug, compact(base))].append(Observation(normalized, base, observed_packs, cas, invalid))

    norms_by_group = {key: {key[1], *(compact(item.evidence.article) for item in items)}
                      for key, items in groups.items()}
    group_cas = {key: {item.cas for item in items if item.cas} for key, items in groups.items()}
    catalog = _evidence(db, set(by_id), {norm for norms in norms_by_group.values() for norm in norms})
    incoming: dict[str, set[tuple[str, str]]] = defaultdict(set)
    for key, norms in norms_by_group.items():
        for norm in norms:
            incoming[norm].add(key)
    categories = {path: identifier for path, identifier in db.execute(select(Category.path, Category.id))} if apply else {}
    register = controlled.Register.load(db) if apply else controlled.Register()
    weights = get_setting(db, 'completeness_weights') if apply else {}
    threshold = get_setting(db, 'index_threshold') if apply else 0
    for key, items in sorted(groups.items()):
        slug, _ = key
        brand = brands[slug]
        items = sorted(set(items), key=lambda item: (item.evidence.source, item.evidence.url, item.evidence.article,
                                                     item.evidence.name, item.evidence.pack or '', item.evidence.cas or ''))
        article = items[0].article
        norms = norms_by_group[key]
        cas_values = group_cas[key]
        raw = {'sources': sorted({item.evidence.source for item in items}),
               'urls': sorted({item.evidence.url for item in items})}
        hits = {identifier: product for norm in norms for identifier, product in catalog.get(norm, {}).items()}
        own = {identifier: product for identifier, product in hits.items() if product.brand_id == brand.id}
        channel = ({'edqm', 'usp'} if slug == 'sigma-aldrich' else
                   {'sigma-aldrich'} if slug in ('edqm', 'usp') else set())
        related = set().union(*(incoming[norm] for norm in norms)) - {key}
        input_overlap = any(k[0] in channel and (len(group_cas[k]) != 1 or _same_or_uncertain_cas(cas_values, group_cas[k]))
                            for k in related)
        catalog_overlap = any(by_id[p.brand_id] in channel and (
            verified_identity(p) or _same_or_uncertain_cas(cas_values, _catalog_cas(p))) for p in hits.values())
        channel_label = slug == 'sigma-aldrich' and any(_CHANNEL_LABEL.search(item.evidence.name) for item in items)
        packs = _packagings(items)
        if input_overlap or catalog_overlap or channel_label:
            report('conflicts', slug, article, 'manufacturer_channel_conflict', productIds=sorted(hits), **raw)
        elif any(k[0] == slug for k in related):
            report('conflicts', slug, article, 'multiple_source_article_groups', **raw)
        elif len(own) > 1:
            report('conflicts', slug, article, 'multiple_catalog_matches', productIds=sorted(own), **raw)
        elif len(cas_values) > 1:
            report('conflicts', slug, article, 'source_cas_conflict', cas=sorted(cas_values), **raw)
        elif packs is None:
            report('conflicts', slug, article, 'packaging_sku_conflict', **raw)
        elif own:
            current = next(iter(own.values()))
            missing_skus = sorted({sku for _, sku in packs.values() if sku and current.id not in catalog.get(compact(sku), {})})
            if not _same_or_uncertain_cas(cas_values, _catalog_cas(current)):
                report('conflicts', slug, article, 'catalog_cas_conflict', productId=current.id, **raw)
            elif missing_skus:
                report('conflicts', slug, article, 'existing_missing_packaging', productId=current.id,
                       packagingSkus=missing_skus, **raw)
            else:
                report('existing', slug, article, 'catalog_match', productId=current.id, status=current.status, **raw)
        else:
            cas = next(iter(cas_values), None)
            details: dict[str, Any] = {**raw, 'cas': cas, 'status': 'moderation',
                                       'packagings': [pack.label_en for pack, _ in packs.values()],
                                       'invalidCas': any(item.invalid_cas for item in items)}
            if apply:
                try:
                    with db.begin_nested() if postgres else nullcontext():
                        product = _create(db, brand, article, items, cas, packs, categories, register, weights, threshold)
                except IntegrityError as exc:
                    # A concurrent editor/import can win the insert after the initial catalog lookup.
                    if not postgres or getattr(exc.orig, 'sqlstate', None) != '23505':
                        raise
                    report('conflicts', slug, article, 'concurrent_catalog_change', **raw)
                    continue
                details.update(productId=product.id, productSlug=product.slug)
            report('created', slug, article, 'missing_from_catalog', **details)
    return {'applied': apply, 'input': input_count, **counts, 'brands': per_brand, 'items': results}

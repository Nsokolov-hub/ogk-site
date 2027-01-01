"""Public warehouse observations, exact product identities and expiring supplier availability.

The durable page queue runs in short worker turns. Adapters use only declared public origins/paths permitted by
current robots rules, identify as a bot and stop at refusals. A changed layout, truncated crawl or unknown stock
marker never counts as a successful empty warehouse. Explicit positive rows without a safe manufacturer/article/
packaging match remain private observations for manager review; this module never creates or publishes products.

The storefront receives only the resulting availability. Supplier names, URLs, prices, quantities and provenance
belong to admin and signed CRM responses. Fetch time and a supplier's declared stock-list date both bound the
evidence lifetime, including when crawling is disabled or a source has stopped responding.
"""

import html
import json
import logging
import re
import time
from collections import defaultdict
from collections.abc import Callable, Iterable
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any
from urllib.parse import urlsplit

import httpx
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session, sessionmaker

from app.catalog import stock_quality
from app.catalog import stock_scheduler as scheduler
from app.catalog.models import Brand, BrandAlias, CompetitorOffer, Packaging, Product
from app.catalog.normalize import brand_key, cas_or_none, clean_spaces, compact, parse_pack, split_pack_suffix
from app.catalog.settings import DEFAULTS, get_setting, set_setting
from app.catalog.stock_sources.base import (
    Offer,
    Page,
    ParseChanged,
    PublicClient,
    PublicTransport,
    Refused,
    TemporaryUnavailable,
    check_answer,
)
from app.catalog.stock_sources.registry import FIRST as EXTRA_FIRST
from app.catalog.stock_sources.registry import META as EXTRA_META
from app.catalog.stock_sources.registry import NAMES as EXTRA_NAMES
from app.catalog.stock_sources.registry import SOURCES as EXTRA_SOURCES
from app.core.config import settings
from app.core.db import as_utc, utcnow
from app.core.logs import event

logger = logging.getLogger(__name__)

# One turn of the worker: then requests to the CRM and indexing get their go.
TURN_SECONDS = 20.0
ATTEMPTS = 3
CHIMMED = 'https://chimmed-new.ru'
SKYGEN = 'https://klad.skygen.com'
# Химмед gives at most ten pages of twenty to one query; a brand with more is asked letter by letter.
CHIMMED_PAGES = 10
NAMES = {'chimmed': 'Химмед', 'skygen': 'Скайклад', **EXTRA_NAMES}
META = {
    'chimmed': {'name': 'Химмед', 'url': f'{CHIMMED}/products/storage', 'origin': CHIMMED,
                'paths': ['/products/storage', '/products/load'], 'status': 'supported'},
    'skygen': {'name': 'Скайклад', 'url': f'{SKYGEN}/catalog/', 'origin': SKYGEN,
               'paths': ['/catalog/'], 'status': 'supported'},
    **EXTRA_META,
}


def enabled() -> bool:
    flag = settings.competitor_stock_enabled
    return settings.environment == 'production' if flag is None else flag


def http_client() -> httpx.Client:
    """Replaced in tests with a client on a mock transport."""
    return httpx.Client(timeout=httpx.Timeout(30, connect=8, read=25), follow_redirects=False,
                        transport=PublicTransport(), trust_env=False,
                        headers={'User-Agent': settings.competitor_user_agent, 'Accept-Language': 'ru'})


def pause(seconds: float) -> None:
    """Replaced in tests: no waiting between the pages."""
    time.sleep(seconds)


_answer = check_answer


# ── Химмед: «Товары в наличии» ──

def chimmed_manufacturers(page: str) -> list[str]:
    """Manufacturers of the warehouse list, from the page /products/storage (its data-letters-and-manufactors)."""
    found = re.search(r"""data-letters-and-manufactors\s*=\s*(['"])(.*?)\1""", page, re.S)
    if not found:
        raise ParseChanged('chimmed: warehouse manufacturers missing')
    letters = json.loads(html.unescape(found.group(2)))
    if not isinstance(letters, dict) or any(not isinstance(groups, list) or
                                           any(not isinstance(group, list) or
                                               any(not isinstance(name, str) for name in group)
                                               for group in groups) for groups in letters.values()):
        raise ParseChanged('chimmed: invalid manufacturers')
    names = [name.strip() for groups in letters.values() for group in groups for name in group if name.strip()]
    if not names:
        raise ParseChanged('chimmed: empty warehouse directory')
    return names


def chimmed_body(maker: str, letter: str, page: int) -> dict[str, Any]:
    # The page's own request; its «perPage» is the number of the page (twenty positions each).
    return {'type': 'storage', 'filterStorage': True, 'filterPromo': False, 'filterManufactor': maker,
            'filterSubType': '', 'subType': '', 'letter': letter, 'otherType': '',
            'pagination': {'currentPage': 1, 'perPage': page}}


def chimmed_link(value: str, identifier: str) -> str:
    """Accept a bare slug, a path or a canonical card. Never append a second prefix or ID."""
    fallback = f'{CHIMMED}/products/storage'
    try:
        target = urlsplit(value.strip())
    except ValueError:
        return fallback
    if (target.netloc or target.scheme) and f'{target.scheme}://{target.netloc}' != CHIMMED:
        return fallback
    slug = target.path.strip('/').removeprefix('products/')
    match = re.fullmatch(r'([a-zA-Z0-9_-]+?)(?:-id=([0-9]+))?', slug)
    if not match or match[1] in {'storage', 'load'} or not re.fullmatch('[0-9]+', identifier):
        return fallback
    if match[2] and match[2] != identifier:
        return fallback
    return f'{CHIMMED}/products/{match[1]}-id={identifier}'


def chimmed_stock(data: dict[str, Any]) -> Page:
    raw = data.get('products')
    rows = raw if isinstance(raw, list) else raw.get('list') if isinstance(raw, dict) else None
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise ParseChanged('chimmed: warehouse rows missing')
    out = Page()
    for row in rows:
        if not {'storage_product', 'art_number', 'id', 'manufactorName'} <= row.keys() or \
                type(row['storage_product']) not in (bool, int) or row['storage_product'] not in (True, False, 0, 1):
            raise ParseChanged('chimmed: warehouse identity or stock marker missing')
        number = clean_spaces(str(row.get('art_number') or ''))
        delayed = row.get('is_delayed')
        known_delay = type(delayed) in (bool, int) and delayed in (False, True, 0, 1)
        if row.get('id') and (not row['storage_product'] or known_delay and delayed):
            out.unavailable_ids.append(str(row['id']))
            continue
        if not known_delay:
            out.incomplete = 'chimmed: actual stock status missing'
            continue
        if not number or not row.get('id'):
            continue
        link = chimmed_link(str(row.get('url') or ''), str(row['id']))
        out.offers.append(Offer(external_id=str(row['id']), brand_name=clean_spaces(str(row.get('manufactorName') or '')),
                         catalog_number=number, name=clean_spaces(str(row.get('name') or '')).strip('"; .')[:500],
                         url=link,
                         cas=cas_or_none(row.get('cas')), pack=clean_spaces(str(row.get('packing') or '')) or None,
                         price=clean_spaces(str(row.get('price') or '')) or None))
    return out


def chimmed_offers(data: dict[str, Any]) -> list[Offer]:
    return chimmed_stock(data).offers


def chimmed_page(client: httpx.Client, task: dict[str, Any], wanted: Callable[[str], bool]) -> Page:
    if task['k'] == 'start':
        page = _answer(client.get(f'{CHIMMED}/products/storage')).text
        # Known brands are checked first; other positive warehouse rows belong in the private review queue.
        makers = sorted(dict.fromkeys(chimmed_manufacturers(page)), key=lambda name: not wanted(name))
        return Page(tasks=[{'s': 'chimmed', 'k': 'list', 'm': m, 'letter': '', 'page': 1} for m in makers])
    maker, letter, number = task['m'], task['letter'], task['page']
    response = _answer(client.post(f'{CHIMMED}/products/load', json=chimmed_body(maker, letter, number),
                                   headers={'Accept': 'application/json', 'X-Requested-With': 'XMLHttpRequest',
                                            'Referer': f'{CHIMMED}/products/storage'}))
    data = response.json()
    if not isinstance(data, dict) or 'totalPages' not in data:
        raise ParseChanged('chimmed: warehouse pagination missing')
    out = chimmed_stock(data)
    if not out.offers and not out.unavailable_ids:
        out.incomplete = out.incomplete or 'empty_warehouse_page'
    if number != 1:
        return out
    pages = int(data.get('totalPages') or 1)
    filters = data.get('filters') or {}
    if not isinstance(filters, dict) or not isinstance(filters.get('firstLettersProducts') or [], list):
        raise ParseChanged('chimmed: invalid warehouse filters')
    letters = [str(x) for x in (filters.get('firstLettersProducts') or [])]
    if pages >= CHIMMED_PAGES and not letter and letters:
        out.tasks = [{**task, 'letter': x, 'page': 1} for x in letters]
    else:
        out.tasks = [{**task, 'page': n} for n in range(2, min(pages, CHIMMED_PAGES) + 1)]
        out.truncated = int(pages >= CHIMMED_PAGES and (bool(letter) or not letters))
    return out


# ── Скайклад: the catalogue of warehouse goods ──

def _skygen_rows(page: str) -> tuple[list[Offer], bool]:
    from app.catalog.stock_sources.html import Document, public_url

    root = Document(page).root
    cards = [node for node in root.walk() if 'product-item' in node.attrs.get('class', '').split()]
    if not cards:
        raise ParseChanged('skygen: warehouse cards missing')
    out = []
    incomplete = False
    for card in cards:
        anchors = [node for node in card.find('a') if 'product-item-title' in node.attrs.get('class', '').split()]
        numbers = [node.text() for node in card.walk() if 'article' in node.attrs.get('class', '').split()]
        label = card.text()
        left = re.search(r'Доступно:\s*(\d+)', label, re.I)
        if (left and int(left.group(1)) == 0) or re.search(r'нет\s+в\s+наличии', label, re.I):
            continue
        if not left:
            incomplete = True
            continue
        link = anchors[0] if len(anchors) == 1 else None
        url = public_url(link.attrs.get('href', ''), f'{SKYGEN}/catalog/', ('/catalog/',)) if link else None
        identifier = re.fullmatch(r'bx_\d+_(\d+)', card.attrs.get('id', ''))
        if not link or not url or not identifier:
            incomplete = True
            continue
        makers = [node.text() for node in card.find('div') if re.match(r'^Производитель:', node.text(), re.I)]
        maker = re.sub(r'^Производитель:\s*', '', makers[-1], flags=re.I) if makers else ''
        number = numbers[0] if len(numbers) == 1 else ''
        name = link.text()[:500]
        props = re.search(r'(?:Фасовка|Упаковка|Объ[её]м):\s*([^:;]+?)(?=\s+[А-ЯA-Z][^:]*:|$)', label)
        suffix = split_pack_suffix(number, None)[1]
        size = re.search(r'(?:^|[\s,(])((?:\d+\s*[xх×]\s*)?\d+(?:[.,]\d+)?\s*'
                         r'(?:мкг|мг|кг|г|мкл|мл|л|ug|mg|kg|g|ul|ml|l|ampoules?|ампулы?|pcs|шт\.?))'
                         r'(?=\s*[,);]|\s*$)', name, re.I)
        pack = props.group(1).strip() if props else size.group(1) if size else suffix.label_en if suffix else None
        sizes = {_pack_size(value) for value in (props.group(1).strip() if props else None,
                                                 size.group(1) if size else None,
                                                 suffix.label_en if suffix else None)} - {None}
        prices = [node.text() for node in card.walk()
                  if 'product-item-price-current' in node.attrs.get('class', '').split()]
        price = re.match(r'[\d\s ,.]+руб\.', prices[0]) if prices else None
        cases = {value for raw in re.findall(r'\b\d{2,7}-\d{2}-\d\b', name) if (value := cas_or_none(raw))}
        out.append(Offer(external_id=identifier.group(1), brand_name=maker, catalog_number=number, name=name,
                         url=url, quantity=int(left.group(1)), pack=pack,
                         cas=next(iter(cases)) if len(cases) == 1 else None,
                         price=clean_spaces(price.group()) if price else None,
                         review_only=not maker or not number or len(sizes) > 1))
        incomplete |= not maker or not number
    return out, incomplete


def skygen_offers(page: str) -> list[Offer]:
    return _skygen_rows(page)[0]


def skygen_page(client: httpx.Client, task: dict[str, Any], wanted: Callable[[str], bool]) -> Page:
    number = task['page']
    response = _answer(client.get(f'{SKYGEN}/catalog/', params={'PAGEN_1': number} if number > 1 else None))
    offers, incomplete = _skygen_rows(response.text)
    out = Page(offers=offers, incomplete='skygen: incomplete warehouse card' if incomplete else None)
    last = max([int(n) for n in re.findall(r'PAGEN_1=(\d+)', response.text)] or [number])
    # Follow the visible pager one page at a time; no arbitrary 120/1000-page tail is discarded.
    if last > number:
        out.tasks = [{**task, 'page': number + 1}]
    return out


SOURCES: dict[str, Callable[[httpx.Client, dict[str, Any], Callable[[str], bool]], Page]] = {
    'chimmed': chimmed_page, 'skygen': skygen_page, **EXTRA_SOURCES}
FIRST: dict[str, dict[str, Any]] = {'chimmed': {'s': 'chimmed', 'k': 'start'},
                                   'skygen': {'s': 'skygen', 'k': 'list', 'page': 1}, **EXTRA_FIRST}

_RUN_STATUSES = {'supported', 'review_only'}
_PAUSE_REASONS = {
    'skygen': 'Автоматический доступ остановлен CAPTCHA. Для возобновления нужен доступный открытый склад или фид.',
}


def paused_sources(config: dict[str, Any]) -> list[str]:
    # Older saved configurations predate pauses. Explicit [] allows an operator to resume the
    # existing connector without changing the configured source list or discarding its history.
    return list(config.get('paused_sources', DEFAULTS['competitor_stock']['paused_sources']))


def _stock_sources(config: dict[str, Any]) -> list[str]:
    paused = set(paused_sources(config))
    return list(dict.fromkeys(source for source in config.get('sources') or ()
                              if source in SOURCES and source in FIRST and source not in paused
                              and META[source]['status'] in _RUN_STATUSES))


def stock_sources(db: Session) -> list[str]:
    return _stock_sources(get_setting(db, 'competitor_stock') or {})


def authorized_feed_sources(db: Session) -> list[str]:
    config = get_setting(db, 'competitor_stock') or {}
    return list(dict.fromkeys(source for source in config.get('authorized_feed_sources') or () if source in META))


def evidence_sources(db: Session) -> list[str]:
    return list(dict.fromkeys([*stock_sources(db), *authorized_feed_sources(db)]))


def source_metadata(db: Session) -> dict[str, dict[str, Any]]:
    config = get_setting(db, 'competitor_stock') or {}
    selected = set(config.get('sources') or ())
    scheduled = set(_stock_sources(config))
    approved_feeds = set(authorized_feed_sources(db))
    each: dict[str, dict[str, Any]] = {}
    for source, meta in META.items():
        status = meta['status']
        mode = 'active' if status == 'supported' else status
        reason = meta.get('reason') or ''
        if status in _RUN_STATUSES and source not in scheduled:
            if source not in selected:
                status = mode = 'disabled'
                reason = 'Источник отключён в настройках обхода остатков.'
            else:
                status = mode = 'paused'
                reason = _PAUSE_REASONS.get(source, 'Автоматическая проверка остатков приостановлена.')
        each[source] = {**meta, 'status': status, 'reason': reason, 'stock_mode': mode,
                        'stock_enabled': enabled() and source in scheduled, 'feed_enabled': source in approved_feeds}
    return each


def prune_run(run: dict[str, Any], sources: Iterable[str]) -> dict[str, Any]:
    """Apply a stock configuration change to previously checkpointed tasks across a restart."""
    allowed = set(sources)
    return {**run, 'queue': [task for task in run['queue'] if task['s'] in allowed],
            'stats': {key: value for key, value in run['stats'].items() if key in allowed},
            'scheduled': {key: value for key, value in run.get('scheduled', {}).items() if key in allowed}}


def previous_source_results(result: dict[str, Any], excluding: Iterable[str]) -> dict[str, Any]:
    active_sources = set(excluding)
    return {source: {'checked_at': result.get('finishedAt'), 'started_at': result.get('startedAt'), **outcome}
            for source, outcome in (result.get('sources') or result.get('stats') or {}).items()
            if source not in active_sources}


# ── their brands → ours ──

class Brands:
    """Exact normalized names and reviewed aliases; ambiguous spellings never choose a manufacturer."""

    def __init__(self, db: Session) -> None:
        directory = {brand.id: brand for brand in db.scalars(select(Brand))}
        canonical: dict[str, str | None] = {}
        for brand_id in directory:
            path: set[str] = set()
            current = brand_id
            while current in directory and current not in canonical and current not in path:
                target = directory[current].merged_into_id
                if target is None:
                    canonical[current] = current
                    break
                path.add(current)
                current = target
            # A broken chain or cycle cannot resolve any of its spellings to an active manufacturer.
            canonical.update(dict.fromkeys(path, canonical.get(current)))

        choices: dict[str, set[str | None]] = defaultdict(set)
        for brand in directory.values():
            choices[brand_key(brand.name)].add(canonical[brand.id])
            choices[brand_key(brand.slug)].add(canonical[brand.id])
        for alias in db.scalars(select(BrandAlias)):
            choices[alias.normalized or brand_key(alias.name)].add(canonical.get(alias.brand_id))
        slugs = {brand.slug: canonical[brand.id] for brand in directory.values()}
        reviewed = {'Agilent Technologies': 'agilent', 'European Pharmacopoeia': 'edqm',
                    **((get_setting(db, 'competitor_stock') or {}).get('brand_aliases') or {})}
        for theirs, slug in reviewed.items():
            if slug in slugs:
                choices[brand_key(theirs)].add(slugs[slug])
        self.keys = {key: match for key, ids in choices.items()
                     if key and len(ids) == 1 and (match := next(iter(ids))) is not None}

    def find(self, name: str) -> str | None:
        return self.keys.get(brand_key(name))


# ── saving a page ──

def match(db: Session, offers: list[tuple[Offer, str]]) -> dict[int, tuple[str, str | None]]:
    """Exact brand/article identities, with CAS conflict and packaging ambiguity rejected.

    A stripped packaging suffix can identify the product only when its known fixed packagings agree. Unknown
    brands, contradictory substance identifiers and different pack sizes remain unlinked for manager review.
    """
    from app.catalog.identity import public_packagings

    by_brand: dict[str, set[str]] = defaultdict(set)
    tries: list[list[str]] = []
    for offer, brand_id in offers:
        full = compact(offer.catalog_number)
        base = compact(split_pack_suffix(offer.catalog_number, parse_pack(offer.pack))[0])
        tries.append([n for n in dict.fromkeys((full, base)) if n])
        by_brand[brand_id].update(tries[-1])
    packs: dict[tuple[str, str], list[Packaging]] = defaultdict(list)
    products: dict[tuple[str, str], Product] = {}
    by_product: dict[str, list[Packaging]] = defaultdict(list)
    candidates: dict[str, Product] = {}
    for brand_id, wanted in by_brand.items():
        for pack, product in db.execute(
                select(Packaging, Product)
                .join(Product, Product.id == Packaging.product_id)
                .where(Product.brand_id == brand_id, Packaging.catalog_number_norm.in_(wanted))):
            packs[(brand_id, str(pack.catalog_number_norm))].append(pack)
            candidates[product.id] = product
        for product in db.scalars(select(Product).where(Product.brand_id == brand_id,
                                                        Product.catalog_number_norm.in_(wanted))):
            products[(brand_id, product.catalog_number_norm)] = product
            candidates[product.id] = product
    if candidates:
        for pack in db.scalars(select(Packaging).where(Packaging.product_id.in_(candidates))):
            by_product[pack.product_id].append(pack)
    approved = {product_id: public_packagings(product, by_product[product_id])
                for product_id, product in candidates.items()}
    out: dict[int, tuple[str, str | None]] = {}
    for i, ((offer, brand_id), numbers) in enumerate(zip(offers, tries, strict=True)):
        if not numbers or offer.review_only:
            continue
        exact_packs = packs.get((brand_id, numbers[0]), [])
        if exact_packs:
            if len(exact_packs) == 1:
                pack = exact_packs[0]
                product = candidates[pack.product_id]
                if pack in approved[product.id] and _cas_agrees(offer, product) and \
                        _pack_agrees(offer, pack, exact_sku=True):
                    out[i] = (product.id, pack.id)
            continue  # An ambiguous fixed SKU must not fall through to a generic product match.
        matched_products = {products[(brand_id, n)].id: products[(brand_id, n)]
                            for n in numbers if (brand_id, n) in products}
        if len(matched_products) != 1:
            continue
        matched_product = next(iter(matched_products.values()))
        if not _cas_agrees(offer, matched_product):
            continue
        fixed = approved[matched_product.id]
        if not fixed:
            if not by_product[matched_product.id]:
                out[i] = (matched_product.id, None)
        else:
            compatible = [pack for pack in fixed if _pack_agrees(offer, pack, exact_sku=False)]
            if len(compatible) == 1:
                out[i] = (matched_product.id, compatible[0].id)
    return out


def _cas_agrees(offer: Offer, product: Product) -> bool:
    theirs = cas_or_none(offer.cas)
    ours = {cas_or_none(c) for c in [product.cas, *(product.alt_cas or [])]} - {None}
    return not theirs or not ours or theirs in ours


_PACK_UNITS = {'ug': ('mass', Decimal('0.000001')), 'mg': ('mass', Decimal('0.001')),
               'g': ('mass', Decimal(1)), 'kg': ('mass', Decimal(1000)),
               'ul': ('volume', Decimal('0.000001')), 'ml': ('volume', Decimal('0.001')),
               'l': ('volume', Decimal(1))}


def _pack_size(raw: str | None) -> tuple[str, Decimal, int] | None:
    parsed = parse_pack(raw)
    if not parsed or not parsed.unit or parsed.amount is None:
        return None
    group, factor = _PACK_UNITS.get(parsed.unit, (parsed.unit, Decimal(1)))
    count = re.match(r'^(\d+)\s*[xх×*]', clean_spaces(raw), re.I)
    return group, parsed.amount * factor, int(count.group(1)) if count else 1


def _pack_agrees(offer: Offer, pack: Packaging, *, exact_sku: bool) -> bool:
    _base, suffix = split_pack_suffix(offer.catalog_number, parse_pack(offer.pack))
    raw = offer.pack or (suffix.label_en if suffix else None)
    theirs = _pack_size(raw)
    ours = _pack_size(pack.label_en) or _pack_size(pack.label_ru)
    if theirs and ours:
        return theirs == ours
    # The full fixed SKU is useful evidence when neither side asserts a contradictory known size.
    return exact_sku and (not raw or not ours or not theirs and compact(raw) in {
        compact(pack.label_en), compact(pack.label_ru)})


def keep_delta(db: Session) -> timedelta:
    return timedelta(days=float((get_setting(db, 'competitor_stock') or {}).get('keep_days') or 10))


def fresh_delta(db: Session) -> timedelta:
    """Positive evidence expires independently of the longer private observation retention."""
    hours = float((get_setting(db, 'competitor_stock') or {}).get('fresh_hours') or 6)
    return min(keep_delta(db), timedelta(hours=hours))


def evidence_floors(db: Session) -> dict[str, datetime]:
    return {source: as_utc(datetime.fromisoformat(stamp))
            for source, stamp in (get_setting(db, 'competitor_evidence_since') or {}).items()}


def _observations(db: Session, cutoff: datetime):
    query = select(CompetitorOffer).where(
        or_(and_(CompetitorOffer.source.in_(stock_sources(db)), stock_quality.web_observation()),
            and_(CompetitorOffer.source.in_(authorized_feed_sources(db)),
                 CompetitorOffer.integration == 'authorized_feed')),
        CompetitorOffer.seen_at > cutoff,
        or_(CompetitorOffer.stock_updated_at.is_(None), CompetitorOffer.stock_updated_at > cutoff),
        or_(CompetitorOffer.quantity.is_(None), CompetitorOffer.quantity > 0))
    for source, floor in evidence_floors(db).items():
        query = query.where(or_(CompetitorOffer.source != source, CompetitorOffer.seen_at >= floor))
    return query


def fresh_offers(db: Session, now: datetime | None = None):
    """One freshness rule for flags, admin, CRM lookup and request snapshots."""
    return _observations(db, (now or utcnow()) - fresh_delta(db))


def history_delta(db: Session) -> timedelta:
    """Keep exact sourcing leads through an outage without extending any availability deadline."""
    return max(keep_delta(db), timedelta(days=30))


def recheck_offers(db: Session, now: datetime):
    recent = _observations(db, now - history_delta(db))
    current = fresh_offers(db, now).with_only_columns(CompetitorOffer.id)
    return recent.where(CompetitorOffer.packaging_id.is_not(None), CompetitorOffer.product_id.is_not(None),
                        CompetitorOffer.id.not_in(current))


def offer_valid_until(db: Session, offer: CompetitorOffer, keep: timedelta | None = None,
                      floors: dict[str, datetime] | None = None) -> datetime:
    evidence_at = as_utc(offer.seen_at)
    if offer.stock_updated_at:
        evidence_at = min(evidence_at, as_utc(offer.stock_updated_at))
    deadline = evidence_at + (keep if keep is not None else fresh_delta(db))
    floor = (floors if floors is not None else evidence_floors(db)).get(offer.source)
    return min(deadline, floor) if floor and as_utc(offer.seen_at) < floor else deadline


def _refresh_flags(db: Session, now: datetime, product_ids: set[str] | None = None) -> int:
    statement = fresh_offers(db, now).join(Packaging, Packaging.id == CompetitorOffer.packaging_id).where(
        CompetitorOffer.product_id.is_not(None), Packaging.product_id == CompetitorOffer.product_id)
    if product_ids is not None:
        if not product_ids:
            return 0
        statement = statement.where(CompetitorOffer.product_id.in_(product_ids))
    until: dict[str, datetime] = {}
    keep = fresh_delta(db)
    floors = evidence_floors(db)
    for offer in db.scalars(statement):
        if offer.product_id:
            deadline = offer_valid_until(db, offer, keep, floors)
            until[offer.product_id] = max(until.get(offer.product_id, deadline), deadline)
    scope = select(Product).where(or_(Product.supplier_stock, Product.id.in_(until)))
    if product_ids is not None:
        scope = scope.where(Product.id.in_(product_ids))
    gone = 0
    for product in db.scalars(scope):
        expiry = until.get(product.id)
        desired = expiry is not None
        previous_expiry = as_utc(product.supplier_stock_until) if product.supplier_stock_until else None
        if product.supplier_stock != desired or previous_expiry != expiry:
            # The search read guard needs the renewed deadline even when availability remains true.
            product.needs_index = True
        if product.supplier_stock != desired:
            gone += int(product.supplier_stock and not desired)
            product.supplier_stock = desired
        product.supplier_stock_until = expiry
    db.flush()
    return gone


def _identity_agrees(row: CompetitorOffer, offer: Offer) -> bool:
    if brand_key(row.brand_name) != brand_key(offer.brand_name) or \
            compact(row.catalog_number) != compact(offer.catalog_number):
        return False
    if row.cas and offer.cas and cas_or_none(row.cas) != cas_or_none(offer.cas):
        return False
    if row.pack and offer.pack:
        old, new = _pack_size(row.pack), _pack_size(offer.pack)
        return old == new if old and new else compact(row.pack) == compact(offer.pack)
    return True


def save(db: Session, source: str, offers: list[Offer], brands: Brands, now: datetime, *,
         page: Page | None = None, run_started: datetime | None = None,
         integration: str = 'public_web') -> tuple[int, int]:
    """(offers kept, offers matched to our products); matched products are «В наличии» at once."""
    if integration == 'authorized_feed' and source not in authorized_feed_sources(db):
        raise ValueError('Для поставщика не включена авторизованная выгрузка')
    # A connector's mistake must not publish an empty SKU, zero stock, external URL or conflicting variant.
    valid: list[Offer] = []
    rejected: list[str] = []
    zero: dict[str, Offer] = {}
    for offer in offers:
        if _valid_offer(source, offer):
            valid.append(offer)
        elif type(offer.quantity) is int and offer.quantity == 0 and _valid_offer(source, offer, allow_zero=True):
            zero[offer.external_id] = offer
        else:
            rejected.append(str(offer.external_id)[:100])
    if rejected:
        stock_quality.invalid_rows(db, source, rejected, now, 'invalid_supplier_row')
        if page:
            page.incomplete = page.incomplete or 'invalid_supplier_row'
    identities: dict[str, set[tuple[str, str, str, str | None]]] = defaultdict(set)
    quantities: dict[str, set[int]] = defaultdict(set)
    prices: dict[str, set[str]] = defaultdict(set)
    for offer in valid:
        identities[offer.external_id].add((brand_key(offer.brand_name), compact(offer.catalog_number),
                                           clean_spaces(offer.pack).casefold(), cas_or_none(offer.cas)))
        if offer.quantity is not None:
            quantities[offer.external_id].add(offer.quantity)
        if offer.price:
            prices[offer.external_id].add(clean_spaces(offer.price))
    ambiguous = {key for key, values in identities.items() if len(values) > 1 or
                 len(quantities[key]) > 1 or len(prices[key]) > 1}
    unique = list({offer.external_id: offer for offer in valid if offer.external_id not in zero}.values())
    branded = [(o, brands.find(o.brand_name)) for o in unique]
    known: list[tuple[Offer, str]] = [(o, b) for o, b in branded
                                     if b and not o.review_only and o.external_id not in ambiguous]
    ours = {known[i][0].external_id: found for i, found in match(db, known).items()}
    existing = {row.external_id: row for row in db.scalars(select(CompetitorOffer).where(
        CompetitorOffer.source == source, CompetitorOffer.external_id.in_([*zero, *(o.external_id for o in unique)]))
        .with_for_update())}
    hits = kept = 0
    products = {row.product_id for row in existing.values() if row.product_id}
    negative = [existing[key] for key, offer in zero.items() if key in existing and
                as_utc(existing[key].seen_at) <= now and _identity_agrees(existing[key], offer)]
    if stock_quality.block_withdrawals(db, source, negative, now, run_started):
        if page:
            page.incomplete = 'mass_negative_stock'
    else:
        for negative_row in negative:
            stock_quality.remove(db, negative_row, 'withdrawn', now)
    changed: list[tuple[CompetitorOffer, dict[str, Any] | None]] = []
    for offer, brand_id in branded:
        product_id, pack_id = ours.get(offer.external_id) or (None, None)
        row = existing.get(offer.external_id)
        before = stock_quality.snapshot(row) if row is not None else None
        observed = min(now, as_utc(offer.stock_updated_at)) if offer.stock_updated_at else now
        if row is not None and (as_utc(row.seen_at) > now or observed < min(as_utc(row.seen_at),
                                as_utc(row.stock_updated_at) if row.stock_updated_at else as_utc(row.seen_at))):
            # A late response or an older supplier file cannot undo a newer observation.
            continue
        same_identity = row is None or _identity_agrees(row, offer)
        if row is not None and row.identity_confirmed and (not same_identity or offer.external_id in ambiguous or
                                                           offer.review_only):
            stock_quality.invalid_rows(db, source, [offer.external_id], now, 'conflicting_supplier_identity')
            if page:
                page.incomplete = page.incomplete or 'conflicting_supplier_identity'
            continue
        if row is not None and row.identity_confirmed and row.packaging_id and row.pack and not offer.pack and not pack_id:
            stock_quality.invalid_rows(db, source, [offer.external_id], now, 'missing_confirmed_pack')
            if page:
                page.incomplete = page.incomplete or 'missing_confirmed_pack'
            continue
        if row is None:
            row = CompetitorOffer(source=source, external_id=offer.external_id, first_seen_at=now)
            db.add(row)
        elif not same_identity:
            # A review-only row is allowed to be corrected; never carry values across two distinct SKUs.
            row.last_quantity = row.last_quantity_at = row.price = row.price_at = None
            row.price_amount = row.price_currency = None
        elif row.last_quantity is None and row.quantity is not None:
            row.last_quantity, row.last_quantity_at = row.quantity, row.seen_at
        if row.price and row.price_at is None:
            row.price_at = row.seen_at
        row.brand_name, row.brand_id = offer.brand_name[:250], brand_id
        row.catalog_number, row.catalog_number_norm = offer.catalog_number[:150], compact(offer.catalog_number)[:150]
        row.name = (offer.name or offer.catalog_number)[:500]
        row.cas = cas_or_none(offer.cas) or (row.cas if same_identity else None)
        row.pack = offer.pack or (row.pack if same_identity else None)
        row.url = offer.url
        quantity_blocked = stock_quality.set_quantity(db, row, offer.quantity, observed)
        price_blocked = stock_quality.set_price(db, row, offer.price, observed)
        if page and page.incomplete is None and (price_blocked or quantity_blocked):
            page.incomplete = 'price_anomaly' if price_blocked else 'quantity_anomaly'
        row.stock_updated_at = offer.stock_updated_at
        row.integration = integration
        row.identity_confirmed = not offer.review_only and offer.external_id not in ambiguous
        row.product_id, row.packaging_id, row.seen_at = product_id, pack_id, now
        changed.append((row, before))
        kept += 1
        if product_id:
            hits += 1
            products.add(product_id)
    db.flush()
    for row, before in changed:
        after = stock_quality.snapshot(row)
        if before is None or stock_quality.material(before) != stock_quality.material(after):
            stock_quality.record(db, source, row.external_id, 'created' if before is None else 'updated', now,
                                 before=before, after=after)
    from app.catalog.stock_names import restore_names

    restore_names(db, products)
    _refresh_flags(db, now, products)
    return kept, hits


def _valid_offer(source: str, offer: Offer, *, allow_zero: bool = False) -> bool:
    if any(not isinstance(value, str) for value in (offer.external_id, offer.brand_name, offer.catalog_number,
                                                   offer.name, offer.url)) or any(
            value is not None and not isinstance(value, str) for value in (offer.cas, offer.pack, offer.price)):
        return False
    if offer.stock_updated_at is not None and not isinstance(offer.stock_updated_at, datetime):
        return False
    if not clean_spaces(offer.external_id) or not clean_spaces(offer.name or offer.catalog_number):
        return False
    if not offer.review_only and not all(clean_spaces(value) for value in (offer.catalog_number, offer.brand_name)):
        return False
    if len(offer.external_id) > 100 or len(offer.url) > 500 or len(offer.catalog_number) > 150 or len(offer.pack or '') > 120:
        return False
    if offer.quantity is not None and (not isinstance(offer.quantity, int) or
                                       isinstance(offer.quantity, bool) or
                                       not (0 if allow_zero else 1) <= offer.quantity <= 2_147_483_647):
        return False
    if any(char.isspace() or char in '\\<>"' for char in offer.url):
        return False
    try:
        parsed = urlsplit(offer.url)
    except ValueError:
        return False
    origin = META.get(source, {}).get('origin')
    return bool(parsed.scheme in ('https', 'http') and parsed.netloc and not parsed.username and
                not parsed.password and (not origin or f'{parsed.scheme}://{parsed.netloc}' == origin))


def save_page(db: Session, source: str, page: Page, brands: Brands, now: datetime, *,
              run_started: datetime | None = None, integration: str = 'public_web') -> tuple[int, int]:
    """Withdraw explicit negatives even during an incomplete crawl; a negative wins over a duplicate positive."""
    if integration == 'authorized_feed' and source not in authorized_feed_sources(db):
        raise ValueError('Для поставщика не включена авторизованная выгрузка')
    unavailable = {value for value in page.unavailable_ids if isinstance(value, str) and 0 < len(value) <= 100}
    if any(not isinstance(value, str) or not 0 < len(value) <= 100 for value in page.unavailable_ids):
        stock_quality.invalid_rows(db, source, [], now, 'invalid_unavailable_id')
        page.incomplete = page.incomplete or 'invalid_unavailable_id'
    affected: set[str] = set()
    if unavailable:
        old = list(db.scalars(select(CompetitorOffer).where(
            CompetitorOffer.source == source, CompetitorOffer.external_id.in_(unavailable),
            CompetitorOffer.seen_at <= now).with_for_update()))
        affected = {row.product_id for row in old if row.product_id}
        if stock_quality.block_withdrawals(db, source, old, now, run_started):
            page.incomplete = 'mass_negative_stock'
        else:
            for row in old:
                stock_quality.remove(db, row, 'withdrawn', now)
        db.flush()
    positives = [offer for offer in page.offers
                 if not isinstance(offer.external_id, str) or offer.external_id not in unavailable]
    kept, hits = save(db, source, positives, brands, now, page=page, run_started=run_started,
                     integration=integration)
    if affected:
        _refresh_flags(db, now, affected)
    return kept, hits


def record_empty_result(db: Session, source: str, now: datetime, started: datetime) -> None:
    rows = list(db.scalars(select(CompetitorOffer).where(CompetitorOffer.source == source,
                                                         CompetitorOffer.seen_at < started,
                                                         stock_quality.web_observation())))
    if not stock_quality.block_disappearance(db, source, rows, now, started):
        stock_quality.invalid_rows(db, source, [], now, 'no_positive_stock_evidence')


def settle(db: Session, now: datetime, finished: Iterable[str], started: datetime, *,
           blocked_sources: dict[str, str] | None = None) -> int:
    """A site checked to the end forgets what it did not show again; older exact matches remain private leads for a limited time;
    products without a fresh matched offer are no longer «В наличии». Returns the products that left."""
    cutoff = now - keep_delta(db)
    broken = get_setting(db, 'competitor_broken_links') or {}
    if broken:
        retained = {url: stamp for url, stamp in broken.items() if as_utc(datetime.fromisoformat(stamp)) > cutoff}
        if retained != broken:
            set_setting(db, 'competitor_broken_links', retained)
    for source in finished:
        missing = list(db.scalars(select(CompetitorOffer).where(CompetitorOffer.source == source,
                                                               CompetitorOffer.seen_at < started,
                                                               stock_quality.web_observation()).with_for_update()))
        if stock_quality.block_disappearance(db, source, missing, now, started):
            if blocked_sources is not None:
                blocked_sources[source] = 'empty_or_mass_disappearance'
            continue
        for row in missing:
            stock_quality.remove(db, row, 'missing', now)
        db.flush()
    # A newly fetched but explicitly old list remains private evidence for review. Its declared date still makes
    # it ineligible in fresh_offers; retention is measured since we last saw the record rather than its old date.
    expired = select(CompetitorOffer).where(or_(
        CompetitorOffer.seen_at <= now - history_delta(db),
        (CompetitorOffer.seen_at <= cutoff) & or_(CompetitorOffer.product_id.is_(None),
                                                   CompetitorOffer.packaging_id.is_(None)),
        CompetitorOffer.quantity <= 0))
    while rows := list(db.scalars(expired.limit(500).with_for_update())):
        for row in rows:
            stock_quality.remove(db, row, 'expired', now)
        db.flush()
    return _refresh_flags(db, now)


# ── the check, in turns ──

# Shared across discovery/refresh and their administrative commands.
lock_commands = scheduler.lock_commands
run_history = scheduler.history


def due(db: Session, now: datetime | None = None) -> bool:
    return enabled() and scheduler.can_progress(db, 'discovery', stock_sources(db), now or utcnow())


def active(db: Session) -> bool:
    return enabled() and bool(get_setting(db, 'competitor_run')) and due(db)


def _command_sources(db: Session, source: str | None, lane: str) -> list[str]:
    if lane == 'refresh':
        from app.catalog.stock_refresh import configured

        candidates = configured(db)
    elif lane == 'discovery':
        candidates = stock_sources(db)
    else:
        return []
    return [candidate for candidate in candidates if source is None or source == candidate]


def request_run(db: Session, source: str | None = None, lane: str = 'discovery') -> bool:
    # A deliberate request for one source may acknowledge a previous access refusal. A global check does not.
    return enabled() and scheduler.command(db, _command_sources(db, source, lane), lane,
                                           cancel=False, acknowledge=source is not None)


def cancel_run(db: Session, source: str | None = None, lane: str = 'discovery') -> bool:
    if lane not in scheduler.RUN_KEYS:
        return False
    return scheduler.command(db, [source] if source else list(META), lane, cancel=True, acknowledge=False)


def start(db: Session, now: datetime, sources: list[str] | None = None) -> dict[str, Any]:
    sources = stock_sources(db) if sources is None else sources
    return {'startedAt': now.isoformat(), 'queue': [dict(FIRST[s]) for s in sources],
            'scheduled': {s: [json.dumps(FIRST[s], sort_keys=True)] for s in sources},
            'stats': {s: {'pages': 0, 'offers': 0, 'matched': 0, 'errors': 0, 'truncated': 0, 'refused': None,
                          'incomplete': None}
                      for s in sources}}


def prepare_run(db: Session, lane: str, candidates: list[str], now: datetime,
                build: Callable[[Session, datetime, list[str] | None], dict[str, Any]]) -> dict[str, Any]:
    command = scheduler.take_commands(db, lane)
    saved = get_setting(db, scheduler.RUN_KEYS[lane])
    states = scheduler.state(db)
    requested = [source for source in command.get('requested', []) if source in candidates and
                 not states.get(source, {}).get('manual_required')]
    if saved:
        run = prune_run(saved, candidates)
        pending = {task['s'] for task in run['queue']}
        scheduled = scheduler.due_sources(db, candidates, lane, now)
        scheduled = [source for source in scheduled if source not in run['stats'] or
                     run['stats'][source].get('completed_at')]
        fresh = [source for source in dict.fromkeys([*requested, *scheduled]) if source not in pending]
        if fresh:
            added = build(db, now, fresh)
            run['queue'].extend(added['queue'])
            run['scheduled'].update(added['scheduled'])
            for source, stats in added['stats'].items():
                run['stats'][source] = {**stats, 'started_at': now.isoformat()}
    else:
        scheduled = scheduler.due_sources(db, candidates, lane, now)
        sources = requested or scheduled
        run = build(db, now, sources)
    scheduler.apply_stops(run, command.get('cancelled', []), states)
    return run


def source_schedule_state(db: Session) -> dict[str, dict[str, Any]]:
    now = utcnow()
    states = scheduler.state(db)
    config = get_setting(db, 'competitor_stock') or {}
    result: dict[str, dict[str, Any]] = {source: dict(states.get(source, {})) for source in META}
    for lane, field in [('discovery', 'next_discovery_at'), ('refresh', 'next_refresh_at')]:
        candidates = set(_command_sources(db, None, lane)) if enabled() else set()
        checks = get_setting(db, scheduler.RESULT_KEYS[lane]) or {}
        run = get_setting(db, scheduler.RUN_KEYS[lane]) or {}
        queued = {task['s'] for task in run.get('queue', [])} | set(scheduler.commands(db, lane).get('requested', []))
        for source, row in result.items():
            if source not in candidates or row.get('manual_required'):
                row[field] = None
                continue
            next_at = now if source in queued else scheduler.next_regular(config, checks, source, lane, now)
            retry_at = scheduler.stamp(row.get('retry_at'))
            row[field] = max(now, next_at, retry_at or now).isoformat()
    return result


def _enqueue(run: dict[str, Any], source: str, tasks: list[dict[str, Any]]) -> None:
    scheduled = run.setdefault('scheduled', {}).setdefault(source, [])
    keys = set(scheduled)
    for task in tasks:
        task = {key: value for key, value in task.items() if key != 'tries'}
        if task.get('s') != source:
            raise ParseChanged('cross-source task')
        key = json.dumps(task, sort_keys=True)
        if key in keys:
            continue
        scheduled.append(key)
        keys.add(key)
        run['queue'].append(task)


def _next_task(run: dict[str, Any], counts: dict[str, int], limit: int,
               source_states: dict[str, dict[str, Any]] | None = None) -> dict[str, Any] | None:
    """Round-robin sources; a batch limit pauses work, never throws away discovered pages.

    A large catalogue must not monopolize the queue while other sources wait behind hundreds of its pages.
    The remaining queue and duplicate keys survive worker turns/restarts in competitor_run.
    """
    sources = list(run['stats'])
    last = run.get('lastSource')
    if last in sources:
        start_at = sources.index(last) + 1
        sources = sources[start_at:] + sources[:start_at]
    now = utcnow()
    for source in sources:
        if counts.get(source, 0) >= limit or scheduler.blocked((source_states or {}).get(source, {}), now):
            continue
        for index, task in enumerate(run['queue']):
            if task['s'] == source:
                run['lastSource'] = source
                counts[source] = counts.get(source, 0) + 1
                return run['queue'].pop(index)
    return None


def turn(sessions: sessionmaker[Session], seconds: float = TURN_SECONDS) -> dict[str, Any] | None:
    """One exclusive turn, checkpointing the data changes and remaining queue in the same transaction."""
    with scheduler.turn_lock(sessions) as acquired:
        return _turn(sessions, seconds) if acquired else None


def _defer(run: dict[str, Any], task: dict[str, Any], stats: dict[str, Any], entry: dict[str, Any]) -> None:
    source = task['s']
    stats['temporary_errors'] = stats.get('temporary_errors', 0) + 1
    if task.get('tries', 0) + 1 < ATTEMPTS and entry.get('failures', 0) < ATTEMPTS:
        run['queue'].append({**task, 'tries': task.get('tries', 0) + 1})
    else:
        stats['errors'] += 1
        stats['incomplete'] = entry.get('reason') or 'temporary_error'
        run['queue'] = [pending for pending in run['queue'] if pending['s'] != source]


def _public_client(client: httpx.Client, source: str, config: dict[str, Any]) -> PublicClient:
    meta = META[source]
    return PublicClient(client, str(meta['origin']), settings.competitor_user_agent, list(meta['paths']),
                        pause_seconds=float(scheduler.policies(config, source)['pause_seconds']), pause=pause)


def _turn(sessions: sessionmaker[Session], seconds: float) -> dict[str, Any] | None:
    with sessions.begin() as db:
        # Freshness must continue to expire even when crawling is off, blocked, not due or indefinitely incomplete.
        settle(db, utcnow(), [], utcnow())
        if not due(db):
            return None
        run = prepare_run(db, 'discovery', stock_sources(db), utcnow(), start)
        set_setting(db, 'competitor_run', run)
        config = get_setting(db, 'competitor_stock') or {}
        source_states = scheduler.state(db)
        page_limit = int(config.get('max_pages_per_source') or 120)
        brands = Brands(db)
    deadline = time.monotonic() + seconds
    first = True
    counts: dict[str, int] = {}
    with http_client() as client:
        clients: dict[str, PublicClient] = {}
        while run['queue'] and time.monotonic() < deadline:
            task = _next_task(run, counts, max(1, page_limit), source_states)
            if task is None:
                break
            source, stats = task['s'], run['stats'][task['s']]
            if stats['refused']:
                continue
            pause_seconds = float(scheduler.policies(config, source)['pause_seconds'])
            previous = scheduler.stamp(source_states.get(source, {}).get('last_attempt_at'))
            if not first or previous and (utcnow() - previous).total_seconds() < pause_seconds:
                pause(pause_seconds)
            first = False
            temporary: TemporaryUnavailable | None = None
            refusal: str | None = None
            try:
                if source not in clients:
                    clients[source] = _public_client(client, source, config)
                page = SOURCES[source](clients[source], task, lambda name: brands.find(name) is not None)  # type: ignore[arg-type]
                if any(t.get('s') != source for t in page.tasks):
                    raise ParseChanged('cross-source task')
            except TemporaryUnavailable as exc:
                temporary = exc
                event(logger, 'competitor_temporary_error', logging.WARNING, source=source, answer=str(exc))
            except Refused as exc:
                reason = refusal = str(exc)
                if source in clients and reason in ('robots_disallow', 'path_not_allowed', 'redirect_loop', 'redirect_limit',
                              'redirect_requires_review', 'origin_not_allowed'):
                    # Skip this disallowed/broken link, without requesting it or erasing permitted sibling pages.
                    stats['incomplete'] = reason
                    stats['refused'] = reason if not any(t['s'] == source for t in run['queue']) else None
                else:
                    stats['refused'] = reason
                    run['queue'] = [t for t in run['queue'] if t['s'] != source]
                event(logger, 'competitor_refused', logging.WARNING, source=source, answer=str(exc))
            except ParseChanged as exc:
                stats['incomplete'] = str(exc)[:200]
                # One discontinued or incomplete card does not invalidate independent warehouse/category pages.
                event(logger, 'competitor_parser_changed', logging.WARNING, source=source, error=str(exc)[:200])
            except httpx.RequestError as exc:
                temporary = TemporaryUnavailable(type(exc).__name__)
                event(logger, 'competitor_temporary_error', logging.WARNING, source=source, answer=str(temporary))
            except (httpx.HTTPError, ValueError, KeyError) as exc:
                if task.get('tries', 0) + 1 < ATTEMPTS:
                    run['queue'].append({**task, 'tries': task.get('tries', 0) + 1})
                else:
                    stats['errors'] += 1
                event(logger, 'competitor_page_failed', logging.WARNING, source=source, error=type(exc).__name__)
            else:
                with sessions.begin() as db:
                    kept, hits = save_page(db, source, page, brands, utcnow(),
                                           run_started=datetime.fromisoformat(stats.get('started_at', run['startedAt'])))
                    source_states[source] = scheduler.record_attempt(db, source, success=True)
                    _enqueue(run, source, page.tasks)
                    stats['pages'] += 1
                    stats['offers'] += kept
                    stats['matched'] += hits
                    stats['truncated'] += page.truncated
                    if page.incomplete:
                        stats['incomplete'] = page.incomplete
                    set_setting(db, 'competitor_run', run)
                continue
            with sessions.begin() as db:
                clients.pop(source, None)
                if temporary:
                    source_states[source] = scheduler.record_attempt(db, source, success=False,
                        reason=str(temporary), temporary=True, retry_after=temporary.retry_after)
                    _defer(run, task, stats, source_states[source])
                else:
                    source_states[source] = scheduler.record_attempt(db, source, success=False, reason=refusal)
                set_setting(db, 'competitor_run', run)
    with sessions.begin() as db:
        result = finalize_ready(db, run, 'discovery')
    if run['queue']:
        return run
    event(logger, 'competitor_checked', left=result.get('left', 0), **{s: st['matched'] for s, st in run['stats'].items()})
    return result


def finalize_ready(db: Session, run: dict[str, Any], lane: str) -> dict[str, Any]:
    """Publish each source's final outcome promptly, even if another source is cooling down for days.

    Ready sources have no remaining tasks. Reconciliation is scoped to the individual source's start time,
    and any anomaly changes its completion flag before history is recorded. The next interval can start
    while another source's durable queue remains deferred.
    """
    now = utcnow()
    pending = {task['s'] for task in run['queue']}
    ready = {source: stats for source, stats in run['stats'].items()
             if source not in pending and not stats.get('completed_at')}
    for source, stats in ready.items():
        started = datetime.fromisoformat(stats.get('started_at', run['startedAt']))
        if lane == 'discovery' and not any((stats.get('offers'), stats.get('refused'), stats.get('incomplete'),
                                            stats.get('errors'), stats.get('truncated'))):
            record_empty_result(db, source, now, started)
            stats['incomplete'] = 'no_positive_stock_evidence'
        complete = not any(stats.get(key) for key in ('refused', 'errors', 'truncated', 'incomplete'))
        if lane == 'discovery' and complete:
            blocked: dict[str, str] = {}
            gone = settle(db, now, [source], started, blocked_sources=blocked)
            run['left'] = run.get('left', 0) + gone
            if source in blocked:
                stats['incomplete'] = blocked[source]
                complete = False
        stats.update(completed_at=now.isoformat(), checked_at=now.isoformat(), started_at=started.isoformat(),
                     complete=complete)
    if ready and lane == 'discovery':
        products = _count_products(db)
        for source, stats in ready.items():
            stats['products'] = products.get(source, 0)
    result_key, run_key = scheduler.RESULT_KEYS[lane], scheduler.RUN_KEYS[lane]
    result = get_setting(db, result_key) or {}
    if ready or not run['queue']:
        previous = previous_source_results(result, ready)
        result = {'startedAt': run['startedAt'], 'finishedAt': now.isoformat(),
                  'sources': {**previous, **ready}}
        if lane == 'discovery':
            result['left'] = run.get('left', 0)
        else:
            result['scope'] = 'known_stock'
        if ready:
            scheduler.record_history(db, lane, {**run, 'stats': ready}, result)
        set_setting(db, result_key, result)
    set_setting(db, run_key, run if run['queue'] else None)
    return result


def _count_products(db: Session) -> dict[str, int]:
    rows = db.execute(fresh_offers(db).with_only_columns(CompetitorOffer.source, CompetitorOffer.product_id)
                      .where(CompetitorOffer.product_id.is_not(None)).distinct()).all()
    out: dict[str, int] = defaultdict(int)
    for source, _product in rows:
        out[source] += 1
    return dict(out)


def run_all(sessions: sessionmaker[Session]) -> dict[str, Any] | None:
    """The whole check at once (`cli competitors`): turns until the queue is empty."""
    result = None
    while True:
        step = turn(sessions, seconds=TURN_SECONDS)
        if step is None or 'finishedAt' in step:
            return step or result
        result = step
        with sessions() as db:
            if not due(db):
                # Explicit cooldowns are durable. The CLI returns progress instead of busy-waiting on them.
                return result


# ── for the admin panel ──

def status(db: Session) -> dict[str, Any]:
    config = get_setting(db, 'competitor_stock') or {}
    sources = _stock_sources(config)
    run = get_setting(db, 'competitor_run')
    run = prune_run(run, sources) if run else None
    results = get_setting(db, 'competitor_results') or {}
    refresh = get_setting(db, 'competitor_refresh_run')
    refresh = prune_run(refresh, sources) if refresh else None
    in_stock = db.scalar(select(func.count()).select_from(Product).where(
        Product.supplier_stock, Product.supplier_stock_until > utcnow())) or 0
    review = db.scalar(select(func.count()).select_from(fresh_offers(db).where(
        or_(CompetitorOffer.product_id.is_(None), CompetitorOffer.packaging_id.is_(None),
            CompetitorOffer.product_id.in_(select(Product.id).where(Product.status == 'moderation')))).subquery())) or 0
    return {'enabled': enabled(), 'settings': {**config, 'paused_sources': paused_sources(config)}, 'last': results or None,
            'running': {'startedAt': run['startedAt'], 'left': len(run['queue']), 'stats': run['stats']}
            if run and run['stats'] else None,
            'productsInStock': int(in_stock), 'pendingReview': int(review), 'names': NAMES,
            'sources': source_metadata(db), 'sourceState': source_schedule_state(db),
            'history': run_history(db),
            'refresh': {'running': {'startedAt': refresh['startedAt'], 'left': len(refresh['queue']),
                                    'stats': refresh['stats']} if refresh and refresh['stats'] else None,
                        'last': get_setting(db, 'competitor_refresh_results') or None}}


def offers_of(db: Session, product_id: str, now: datetime | None = None) -> list[dict[str, Any]]:
    rows = db.scalars(fresh_offers(db, now).where(CompetitorOffer.product_id == product_id)
                      .order_by(CompetitorOffer.source, CompetitorOffer.seen_at.desc()))
    return [{'source': r.source, 'sourceName': NAMES.get(r.source, r.source), 'name': r.name,
             'catalogNumber': r.catalog_number, 'pack': r.pack, 'quantity': r.quantity, 'price': r.price, 'url': r.url,
             'packagingId': r.packaging_id, 'seenAt': as_utc(r.seen_at).isoformat(),
             'stockUpdatedAt': as_utc(r.stock_updated_at).isoformat() if r.stock_updated_at else None,
             'validUntil': offer_valid_until(db, r).isoformat()} for r in rows]

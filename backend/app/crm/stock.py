"""Private stock catalogue for the CRM. Uses the existing signed CRM channel, never a public route."""

import base64
import binascii
import hashlib
import json
from datetime import datetime, timedelta
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Request
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator
from sqlalchemy import and_, exists, false, func, literal, or_, select, tuple_
from sqlalchemy.orm import Session, aliased

from app.admin.audit import record
from app.catalog import supplier_management
from app.catalog.identity import CHANNEL_SLUG, MASTER_SLUG, indexed_as_alias, verified_identity
from app.catalog.models import Brand, CompetitorOffer, Packaging, Product
from app.catalog.settings import get_setting
from app.catalog.stock_availability import iso, offer_view, public_products
from app.core.config import settings
from app.core.db import DB, as_utc, utcnow
from app.core.errors import DomainError
from app.crm.events import address_allowed, verify
from app.crm.models import CrmEvent
from app.crm.stock_exchange import Exchange, row_key
from app.requests.service import advisory

router = APIRouter(include_in_schema=False)


class StockIn(BaseModel):
    model_config = ConfigDict(extra='forbid')
    mode: Literal['catalog', 'review', 'recheck'] = 'catalog'
    q: str = Field(default='', max_length=200)
    source: str = Field(default='', max_length=30)
    brand: str = Field(default='', max_length=200)
    cursor: str | None = Field(default=None, max_length=4096)
    limit: int = Field(default=100, ge=1, le=200)
    as_of: datetime | None = None
    include_import: bool = False
    include_suggestions: bool = False
    include_sources: bool = True
    selected_ids: list[Annotated[str, Field(min_length=1, max_length=73)]] = Field(default_factory=list, max_length=80)

    @model_validator(mode='after')
    def selection_matches_view(self) -> 'StockIn':
        if self.mode == 'recheck' and (self.include_import or self.selected_ids):
            raise ValueError('История проверок не предназначена для публикации')
        if self.include_suggestions and (self.mode != 'review' or not 1 <= len(self.selected_ids) <= 5):
            raise ValueError('Совпадения проверяются только для выбранных спорных предложений')
        if any(row_key(self.mode, row) is None for row in self.selected_ids):
            raise ValueError('Некорректный идентификатор строки каталога')
        return self


def cursor_token(key: list[str], body: StockIn, at: datetime) -> str:
    payload = [body.mode, body.q, body.source, body.brand, iso(at), key]
    return base64.urlsafe_b64encode(json.dumps(payload, ensure_ascii=False).encode()).decode().rstrip('=')


def read_cursor(body: StockIn, at: datetime) -> list[str] | None:
    if not body.cursor:
        return None
    try:
        values = json.loads(base64.urlsafe_b64decode(body.cursor + '=' * (-len(body.cursor) % 4)))
        if values[:5] != [body.mode, body.q, body.source, body.brand, iso(at)]:
            raise ValueError('different filters')
        key = values[5]
        expected = 1 if body.mode == 'review' else 2
        if len(values) != 6 or not isinstance(key, list) or len(key) != expected or any(
                not isinstance(part, str) or len(part) > 36 for part in key):
            raise ValueError('key')
        return key
    except (ValueError, TypeError, IndexError, binascii.Error):
        raise DomainError('STOCK_CURSOR_INVALID', 'Страница каталога устарела. Обновите список', 422, 'cursor') from None


def review_needed():
    return or_(CompetitorOffer.product_id.is_(None), CompetitorOffer.packaging_id.is_(None),
               CompetitorOffer.product_id.in_(select(Product.id).where(Product.status == 'moderation')))


def source_status(db: Session) -> list[dict[str, Any]]:
    from app.catalog.competitors import fresh_offers, source_metadata, source_schedule_state

    results = get_setting(db, 'competitor_results') or {}
    checks = results.get('sources') or results.get('stats') or {}
    run = get_setting(db, 'competitor_run') or {}
    current = run.get('stats') or {}
    refresh_result = get_setting(db, 'competitor_refresh_results') or {}
    refresh_checks = refresh_result.get('sources') or {}
    refresh_run = get_setting(db, 'competitor_refresh_run') or {}
    refresh_current = refresh_run.get('stats') or {}
    config = get_setting(db, 'competitor_stock') or {}
    # A page may repeat a warehouse row. Persisted observations and exact, fresh packaging matches explain
    # the difference between rows parsed, rows awaiting review and goods usable by our catalogue.
    stored = {source: (count, date, latest) for source, count, date, latest in db.execute(
        select(CompetitorOffer.source, func.count(), func.max(CompetitorOffer.stock_updated_at),
               func.max(CompetitorOffer.seen_at))
        .group_by(CompetitorOffer.source))}
    review_counts = dict(db.execute(select(CompetitorOffer.source, func.count()).where(review_needed())
        .group_by(CompetitorOffer.source)).all())
    fresh = fresh_offers(db)
    fresh_counts = dict(db.execute(fresh.with_only_columns(CompetitorOffer.source, func.count())
                                  .group_by(CompetitorOffer.source)).all())
    exact_counts = dict(db.execute(fresh.join(Packaging, and_(
        Packaging.id == CompetitorOffer.packaging_id, Packaging.product_id == CompetitorOffer.product_id))
        .with_only_columns(CompetitorOffer.source, func.count(func.distinct(CompetitorOffer.packaging_id)))
        .group_by(CompetitorOffer.source)).all())
    pending: dict[str, int] = {}
    for task in run.get('queue') or []:
        pending[task['s']] = pending.get(task['s'], 0) + 1
    refresh_pending: dict[str, int] = {}
    for task in refresh_run.get('queue') or []:
        refresh_pending[task['s']] = refresh_pending.get(task['s'], 0) + 1
    sources = []
    schedule_state = source_schedule_state(db)
    for code, meta in sorted(source_metadata(db).items(), key=lambda entry: entry[1]['name']):
        scheduling = meta['stock_mode'] in ('active', 'review_only')
        check = {'checked_at': results.get('finishedAt'), **checks[code]} if code in checks else None
        if scheduling and code in current and not current[code].get('completed_at'):
            # Do not present a previous completed check as the outcome of the active crawl. Its counters
            # are available immediately, including sources that found only offers for manager review.
            check = {'checked_at': None, **current[code], 'complete': False, 'running': True,
                     'started_at': run.get('startedAt'), 'pending_pages': pending.get(code, 0)}
        refresh = ({'checked_at': refresh_result.get('finishedAt'), 'running': False,
                    'started_at': refresh_result.get('startedAt'), **refresh_checks[code]}
                   if code in refresh_checks else None)
        if scheduling and code in refresh_current and not refresh_current[code].get('completed_at'):
            refresh = {'checked_at': None, **refresh_current[code], 'complete': False, 'running': True,
                       'started_at': refresh_run.get('startedAt'), 'pending_pages': refresh_pending.get(code, 0)}
        if refresh is not None:
            # A known-stock refresh is narrower than catalogue discovery. Keep its history/progress separate
            # rather than replacing a completed warehouse crawl with a misleading partial result.
            check = {**(check or {}), 'refresh': {**refresh, 'scope': 'known_stock',
                     'interval_hours': config.get('refresh_hours') or 2,
                     'fresh_hours': config.get('fresh_hours') or 6}}
        if check is not None or code in stored:
            count, stock_date, latest = stored.get(code, (0, None, None))
            check = {**(check or {}), 'stored_offers': int(count),
                     'fresh_offers': int(fresh_counts.get(code, 0)),
                     'exact_packagings': int(exact_counts.get(code, 0)),
                     'pending_review': int(review_counts.get(code, 0))}
            if latest and not fresh_counts.get(code):
                check['last_seen_at'] = iso(latest)
            if stock_date:
                check['stock_data_as_of'] = as_utc(stock_date).isoformat()
        sources.append({'id': code, 'name': meta['name'], 'status': meta['status'], 'reason': meta['reason'],
                        'stock_mode': meta['stock_mode'], 'stock_enabled': meta['stock_enabled'], 'last_check': check,
                        'url': meta.get('url'), 'integration': 'pdf' if code == 'csdb' else 'public_http',
                        'schedule': schedule_state.get(code, {}), 'feed_enabled': meta.get('feed_enabled', False)})
    return sources


def _views(db: Session):
    from functools import partial

    from app.catalog.competitors import evidence_floors, fresh_delta

    return partial(offer_view, db, broken=get_setting(db, 'competitor_broken_links') or {},
                   lifetime=fresh_delta(db), floors=evidence_floors(db), include_procurement=True)


def catalog(db: Session, body: StockIn, at: datetime, key: list[str] | None) -> tuple[
        list[dict[str, Any]], bool, list[str] | None, int | None]:
    from app.catalog.competitors import fresh_offers, recheck_offers

    current = max(as_utc(at), as_utc(utcnow()))
    history = body.mode == 'recheck'
    observations = recheck_offers(db, current) if history else fresh_offers(db, current)
    if body.source:
        observations = observations.where(CompetitorOffer.source == body.source)
    supplier_keys = observations.with_only_columns(
        CompetitorOffer.product_id.label('product_id'), CompetitorOffer.packaging_id.label('packaging_id')
    ).join(Packaging, and_(Packaging.id == CompetitorOffer.packaging_id,
                          Packaging.product_id == CompetitorOffer.product_id))
    other = aliased(Packaging)
    single_pack = ~exists(select(other.id).where(other.product_id == Product.id, other.id != Packaging.id))
    # The explicit identity review retains historic placeholders. Query its two indexed slugs, never scan
    # the full product catalogue for JSON, and count only the reviewed public packaging for own stock.
    reviewed = list(db.scalars(select(Product).where(Product.slug.in_([MASTER_SLUG, CHANNEL_SLUG]))))
    aliases = [product.id for product in reviewed if indexed_as_alias(db, product)]
    approved = {product.id: identity['verifiedPackagingId'] for product in reviewed
                if (identity := verified_identity(product)) and isinstance(identity.get('verifiedPackagingId'), str)}
    if body.source or history:
        eligible = supplier_keys.distinct().subquery('eligible_stock')
    else:
        pack_stock = select(Packaging.product_id.label('product_id'), Packaging.id.label('packaging_id')).where(
            Packaging.availability == 'in_stock')
        approved_pairs = [and_(Product.id == product_id, Packaging.id == pack_id)
                          for product_id, pack_id in approved.items()]
        approved_pack = or_(*approved_pairs) if approved_pairs else false()
        product_stock = select(Product.id.label('product_id'), Packaging.id.label('packaging_id')).join(
            Packaging, Packaging.product_id == Product.id).where(
                Product.availability == 'in_stock', or_(single_pack, approved_pack))
        # Deduplicate stock evidence before pagination. Starting from these narrow keys avoids a
        # correlated supplier EXISTS for every product/packaging in the full catalogue.
        eligible = supplier_keys.union(pack_stock, product_stock).subquery('eligible_stock')
    query = select(Product, Packaging, Brand).select_from(eligible).join(
        Product, Product.id == eligible.c.product_id).join(
        Packaging, and_(Packaging.id == eligible.c.packaging_id, Packaging.product_id == Product.id)).join(
        Brand, Brand.id == Product.brand_id).where(public_products(db))
    if aliases:
        query = query.where(Product.id.not_in(aliases))
    for product_id, pack_id in approved.items():
        query = query.where(or_(Product.id != product_id, Packaging.id == pack_id))
    if history:
        # A lead already confirmed by any source belongs only on the main tab.
        live = fresh_offers(db, current).with_only_columns(CompetitorOffer.packaging_id).join(
            Packaging, and_(Packaging.id == CompetitorOffer.packaging_id,
                            Packaging.product_id == CompetitorOffer.product_id))
        query = query.where(Packaging.id.not_in(live), Packaging.availability != 'in_stock',
                            ~and_(Product.availability == 'in_stock', or_(single_pack, *[
                                Packaging.id == value for value in approved.values()])))
    if body.q.strip():
        query = query.where(or_(*(col.icontains(body.q.strip(), autoescape=True) for col in
                            (Product.name_ru, Product.name_en, Product.catalog_number, Product.cas,
                             Packaging.catalog_number, Brand.name))))
    if body.brand.strip():
        query = query.where(or_(Brand.name.icontains(body.brand.strip(), autoescape=True), Brand.slug == body.brand.strip()))
    if body.selected_ids:
        pairs = [row_key('catalog', row) for row in body.selected_ids]
        query = query.where(tuple_(Product.id, Packaging.id).in_(pairs))
    if key:
        query = query.where(or_(Product.id > key[0], and_(Product.id == key[0], Packaging.id > key[1])))
    count = body.include_sources and not key
    query_with_total = query.add_columns(func.count().over() if count else literal(None))
    found = list(db.execute(query_with_total.order_by(Product.id, Packaging.id).limit(body.limit + 1)))
    selected = found[:body.limit]
    pack_ids = [pack.id for _, pack, _, _ in selected]
    offers = list(db.scalars(observations.join(Packaging, Packaging.id == CompetitorOffer.packaging_id).where(
                            CompetitorOffer.packaging_id.in_(pack_ids),
                            CompetitorOffer.product_id == Packaging.product_id)
                            .order_by(CompetitorOffer.source, CompetitorOffer.id))) if pack_ids else []
    by_pack: dict[str, list[CompetitorOffer]] = {}
    for offer in offers:
        by_pack.setdefault(offer.packaging_id or '', []).append(offer)
    rows: list[dict[str, Any]] = []
    exchange = Exchange(db) if body.include_import and selected else None
    view = _views(db)
    for product, pack, brand, _ in selected:
        evidence = by_pack.get(pack.id, [])
        has_own = pack.availability == 'in_stock' or product.availability == 'in_stock' and (product.id in approved or
            db.scalar(select(func.count()).select_from(Packaging).where(Packaging.product_id == product.id)) == 1)
        # The crawler can withdraw a row between the two SELECTs. Never synthesize evidence for it.
        if not evidence and (history or not has_own or body.source):
            raise DomainError('STOCK_VIEW_CHANGED', 'Наличие изменилось. Обновите список', 409)
        identity = verified_identity(product)
        rows.append({'id': f'{product.id}:{pack.id}', 'product_id': product.id, 'packaging_id': pack.id,
                     'name': product.name_ru or product.name_en, 'article': pack.catalog_number or product.catalog_number,
                     'cas': product.cas, 'manufacturer': identity['manufacturer'] if identity else brand.name,
                     'purity': product.purity,
                     'packaging': pack.label_ru or pack.label_en, 'availability': 'unknown' if history else 'in_stock',
                     **({'fresh': False, 'reason': 'Подтверждение истекло. Уточните наличие у поставщика.'}
                        if history else {}),
                     'checked_at': iso(max((offer.seen_at for offer in evidence), key=as_utc)) if evidence else iso(at),
                     'product_url': settings.site_url.rstrip('/') + '/product/' + product.slug + '/',
                     'origin': 'own' if has_own else 'supplier',
                     'offers': [view(offer) for offer in evidence]})
        if exchange:
            rows[-1]['import_candidate'] = exchange.catalog(product, pack, brand)
    last = [selected[-1][0].id, selected[-1][1].id] if selected else None
    return rows, len(found) > body.limit, last, (int(found[0][3]) if found else 0) if count else None


def review(db: Session, body: StockIn, at: datetime, key: list[str] | None) -> tuple[list[dict[str, Any]], bool, list[str] | None]:
    from app.catalog.competitors import fresh_offers

    query = select(CompetitorOffer).where(review_needed())
    if body.q.strip():
        query = query.where(or_(*(col.contains(body.q.strip(), autoescape=True) for col in
                    (CompetitorOffer.name, CompetitorOffer.catalog_number, CompetitorOffer.cas, CompetitorOffer.brand_name))))
    if body.source:
        query = query.where(CompetitorOffer.source == body.source)
    if body.brand.strip():
        query = query.where(CompetitorOffer.brand_name.contains(body.brand.strip(), autoescape=True))
    if body.selected_ids:
        query = query.where(CompetitorOffer.id.in_(body.selected_ids))
    if key:
        query = query.where(CompetitorOffer.id > key[0])
    found = list(db.scalars(query.order_by(CompetitorOffer.id).limit(body.limit + 1)))
    current = max(as_utc(at), as_utc(utcnow()))
    displayed = found[:body.limit]
    fresh_ids = set(db.scalars(fresh_offers(db, current).with_only_columns(CompetitorOffer.id)
                               .where(CompetitorOffer.id.in_([offer.id for offer in displayed])))) if displayed else set()
    view = _views(db)
    rows: list[dict[str, Any]] = [{'id': offer.id, 'product_id': offer.product_id, 'packaging_id': offer.packaging_id,
             'name': offer.name, 'article': offer.catalog_number, 'cas': offer.cas,
             'manufacturer': offer.brand_name, 'purity': None, 'packaging': offer.pack or '',
             'availability': 'unknown', 'checked_at': iso(offer.seen_at), 'product_url': None,
             'origin': 'supplier', 'fresh': offer.id in fresh_ids,
             'reason': 'Проверьте производителя, артикул и фасовку. Автоматическая публикация отключена.',
             'offers': [view(offer)]} for offer in displayed]
    if body.include_import and rows:
        exchange = Exchange(db)
        for row, offer in zip(rows, displayed, strict=True):
            row['import_candidate'] = exchange.offer(offer)
    if body.include_suggestions:
        from app.catalog.supplier_match import suggest

        for row, offer in zip(rows, displayed, strict=True):
            row['match_suggestions'] = suggest(db, offer)
    return rows, len(found) > body.limit, [found[body.limit - 1].id] if len(found) >= body.limit else None


def handle(db: Session, body: StockIn) -> dict[str, Any]:
    now = utcnow()
    at = as_utc(body.as_of) if body.as_of else now
    if at > now + timedelta(seconds=30) or at < now - timedelta(hours=1):
        raise DomainError('STOCK_VIEW_EXPIRED', 'Обновите каталог: время формирования устарело', 422, 'as_of')
    key = read_cursor(body, at)
    total = None
    if body.mode == 'review':
        rows, more, last = review(db, body, at, key)
    else:
        rows, more, last, total = catalog(db, body, at, key)
    return {'as_of': iso(at), 'items': rows, 'has_more': more, **({'total': total} if total is not None else {}),
            'next_cursor': cursor_token(last, body, at) if more and last else None,
            'sources': source_status(db) if body.include_sources else []}


@router.post('/crm/stock')
async def stock(request: Request, db: DB) -> dict[str, Any]:
    if not settings.crm_events_secret:
        raise DomainError('CRM_EVENTS_DISABLED', 'Связь с CRM не настроена', 503)
    if not address_allowed(request.client.host if request.client else None):
        raise DomainError('CRM_ADDRESS_FORBIDDEN', 'Адрес не разрешён', 403)
    raw = await request.body()
    if len(raw) > 8192:
        raise DomainError('CRM_REQUEST_INVALID', 'Слишком большой запрос каталога', 422)
    verify({key.lower(): value for key, value in request.headers.items()}, raw)
    try:
        body = StockIn.model_validate_json(raw)
    except ValidationError:
        raise DomainError('CRM_REQUEST_INVALID', 'Запрос каталога не прошёл проверку', 422) from None
    return await run_in_threadpool(handle, db, body)


class StockManagementIn(BaseModel):
    model_config = ConfigDict(extra='forbid')
    source: str | None = Field(default=None, max_length=30)
    command: supplier_management.SupplierCommand | None = None
    actor: str | None = Field(default=None, min_length=1, max_length=36)
    request_id: str | None = Field(default=None, pattern=r'^[a-f0-9]{64}$')

    @model_validator(mode='after')
    def command_identity(self) -> 'StockManagementIn':
        if self.command is not None and (not self.actor or not self.request_id):
            raise ValueError('CRM employee and command id required')
        if self.command is None and (self.actor or self.request_id):
            raise ValueError('Read requests have no command id')
        return self


def manage(db: Session, body: StockManagementIn) -> dict[str, Any]:
    if body.command is None:
        return supplier_management.snapshot(db, body.source)
    assert body.request_id is not None and body.actor is not None
    # The CRM idempotency record may not yet be committed if the response was interrupted. The site
    # stores its own receipt in the same transaction as the mutation, including the original payload hash.
    command_type = 'supplier-management'
    advisory(db, f'crm-supplier-command:{body.request_id}')
    payload = body.command.model_dump(mode='json', exclude_unset=True)
    digest = hashlib.sha256(json.dumps({'actor': body.actor, 'command': payload},
                                       sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    previous = db.get(CrmEvent, body.request_id)
    if previous:
        if previous.type != command_type or previous.answer.get('digest') != digest:
            raise DomainError('CRM_EVENT_INVALID', 'Идентификатор команды уже используется', 409)
        return previous.answer['result']
    answer = supplier_management.command(db, body.command, f'CRM:{body.actor}')
    record(db, None, 'setting', 'competitor_stock', 'update', 'Управление поставщиками из CRM',
           after={'actor': body.actor, 'command': payload, 'changed': answer['changed']})
    db.add(CrmEvent(id=body.request_id, type=command_type, answer={'digest': digest, 'result': answer}))
    db.flush()
    return answer


@router.post('/crm/stock-management')
async def stock_management(request: Request, db: DB) -> dict[str, Any]:
    if not settings.crm_events_secret:
        raise DomainError('CRM_EVENTS_DISABLED', 'Связь с CRM не настроена', 503)
    if not address_allowed(request.client.host if request.client else None):
        raise DomainError('CRM_ADDRESS_FORBIDDEN', 'Адрес не разрешён', 403)
    raw = await request.body()
    if len(raw) > 8192:
        raise DomainError('CRM_REQUEST_INVALID', 'Слишком большой запрос управления поставщиками', 422)
    verify({key.lower(): value for key, value in request.headers.items()}, raw)
    try:
        body = StockManagementIn.model_validate_json(raw)
    except ValidationError:
        raise DomainError('CRM_REQUEST_INVALID', 'Запрос не прошёл проверку', 422) from None
    return await run_in_threadpool(manage, db, body)

"""Conservative price normalization, material-change journal and supplier anomaly review."""

import hashlib
import json
import re
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.catalog.models import CompetitorOffer, SupplierOfferChange
from app.catalog.normalize import clean_spaces
from app.catalog.settings import get_setting
from app.core.db import as_utc

_CURRENCIES = {'₽': 'RUB', 'руб': 'RUB', 'руб.': 'RUB', 'rub': 'RUB', 'р.': 'RUB',
               '$': 'USD', 'usd': 'USD', '€': 'EUR', 'eur': 'EUR', 'cny': 'CNY', '¥': None,
               'gbp': 'GBP', '£': 'GBP'}
_QUOTE = re.compile(r'^(?:цена\s+)?(?:по\s+запросу|уточняйте|договорная|on\s+request|upon\s+request)$', re.I)


def price_value(raw: str | None) -> tuple[str, Decimal | None, str | None] | None:
    """Keep the original label and parse solely a single explicit positive amount with an optional currency.

    Currency, price basis, tax, tiers and ambiguous thousand separators are never inferred from a site locale.
    """
    label = clean_spaces(raw)
    if not label or len(label) > 60:
        return None
    if _QUOTE.fullmatch(label):
        return label, None, None
    match = re.fullmatch(r'(?:(\$|€|₽|£|¥|USD|EUR|RUB|GBP|CNY)\s*)?([\d., ]+)'
                         r'(?:\s*(руб\.?|р\.|\$|€|₽|£|¥|USD|EUR|RUB|GBP|CNY))?', label, re.I)
    if not match or match[1] and match[3]:
        return None
    number = match[2].strip()
    currency_label = (match[1] or match[3] or '').lower()
    currency = _CURRENCIES.get(currency_label)
    # Space grouping is common in Russian price labels. Reject malformed grouping instead of joining digits.
    if ' ' in number and not re.fullmatch(r'\d{1,3}(?: \d{3})+(?:[.,]\d{1,6})?', number):
        return None
    number = number.replace(' ', '')
    if ',' in number and '.' in number:
        sep = ',' if number.rfind(',') > number.rfind('.') else '.'
        grouping = '.' if sep == ',' else ','
        whole, frac = number.rsplit(sep, 1)
        if not re.fullmatch(rf'\d{{1,3}}(?:{re.escape(grouping)}\d{{3}})+', whole) or \
                not re.fullmatch(r'\d{1,6}', frac):
            return None
        number = whole.replace(grouping, '') + '.' + frac
    elif ',' in number or '.' in number:
        sep = ',' if ',' in number else '.'
        if number.count(sep) > 1:
            if not re.fullmatch(rf'\d{{1,3}}(?:{re.escape(sep)}\d{{3}})+', number):
                return None
            number = number.replace(sep, '')
        else:
            whole, frac = number.split(sep)
            if not whole.isdigit() or not frac.isdigit() or len(frac) > 6:
                return None
            if len(frac) == 3 and len(whole) <= 3 and not number.startswith('0'):
                # e.g. 1.500 has two distinct interpretations. Keep the label, no normalized amount.
                return label, None, currency
            number = whole + '.' + frac
    try:
        amount = Decimal(number)
    except InvalidOperation:
        return None
    if not amount.is_finite() or not Decimal(0) < amount < Decimal('100000000000000'):
        return None
    return label, amount, currency


def _iso(value: datetime | None) -> str | None:
    return as_utc(value).isoformat() if value is not None else None


def snapshot(row: CompetitorOffer) -> dict[str, Any]:
    return {'offer_id': row.id, 'brand_name': row.brand_name, 'catalog_number': row.catalog_number,
            'name': row.name, 'cas': row.cas, 'pack': row.pack, 'quantity': row.quantity,
            'last_quantity': row.last_quantity, 'last_quantity_at': _iso(row.last_quantity_at),
            'price': row.price, 'price_amount': format(row.price_amount.normalize(), 'f')
            if row.price_amount is not None else None,
            'price_currency': row.price_currency, 'price_at': _iso(row.price_at), 'url': row.url,
            'product_id': row.product_id, 'packaging_id': row.packaging_id,
            'identity_confirmed': row.identity_confirmed, 'seen_at': _iso(row.seen_at),
            'stock_updated_at': _iso(row.stock_updated_at), 'availability': 'in_stock',
            'integration': row.integration or 'public_web'}


def material(state: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in state.items() if key not in
            {'seen_at', 'stock_updated_at', 'last_quantity_at', 'price_at', 'offer_id'}}


def record(db: Session, source: str, external_id: str | None, kind: str, now: datetime, *,
           before: dict[str, Any] | None = None, after: dict[str, Any] | None = None,
           details: dict[str, Any] | None = None, pending: bool = False) -> SupplierOfferChange:
    change = SupplierOfferChange(source=source, external_id=external_id, observed_at=now, kind=kind,
                                 state='pending' if pending else 'applied', before=before, after=after,
                                 details=details or {})
    db.add(change)
    return change


def _threshold(db: Session, name: str, default: int | float, low: float, high: float) -> float:
    value = (get_setting(db, 'competitor_stock') or {}).get(name, default)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high:
        return float(default)
    return float(value)


def set_price(db: Session, row: CompetitorOffer, raw: str | None, now: datetime) -> bool:
    """Returns whether an anomalous price was withheld. An absent/zero price does not displace a valid observation."""
    candidate = price_value(raw)
    if row.price_at and as_utc(row.price_at) > now:
        return False
    if candidate is None:
        if raw and row.price and re.search(r'\d', raw):
            invalid_rows(db, row.source, [row.external_id], now, 'invalid_supplier_price')
            return True
        return False
    label, amount, currency = candidate
    if amount is None and not _QUOTE.fullmatch(label):
        if row.price:
            invalid_rows(db, row.source, [row.external_id], now, 'ambiguous_supplier_price')
            return True
        return False
    previous = price_value(row.price)
    if previous and previous[0] != label and previous[1] is not None and amount is not None and \
            (previous[2] != currency or abs(amount - previous[1]) / previous[1] >=
             Decimal(str(_threshold(db, 'quality_price_ratio', .5, .05, 10)))):
        proposed = {'price': label, 'price_amount': format(amount.normalize(), 'f'), 'price_currency': currency}
        existing = db.scalars(select(SupplierOfferChange).where(
            SupplierOfferChange.source == row.source, SupplierOfferChange.external_id == row.external_id,
            SupplierOfferChange.kind == 'price_anomaly', SupplierOfferChange.state == 'pending')).all()
        same = next((issue for issue in existing if issue.after == proposed and issue.before and
                     issue.before['price'] == row.price), None)
        if same is None:
            record(db, row.source, row.external_id, 'price_anomaly', now, before=snapshot(row), after=proposed,
                   details={'reason': 'currency_changed' if previous[2] != currency else 'price_changed'}, pending=True)
        elif as_utc(same.observed_at) < now:
            same.observed_at = now
        return True
    row.price, row.price_amount, row.price_currency, row.price_at = label, amount, currency, now
    return False


def set_quantity(db: Session, row: CompetitorOffer, candidate: int | None, now: datetime) -> bool:
    previous = row.last_quantity
    # A positive observation without a count means quantity is currently unknown, but the last count and date survive.
    row.quantity = candidate
    if candidate is None:
        return False
    if row.last_quantity_at and as_utc(row.last_quantity_at) > now:
        row.quantity = None
        return False
    if previous and previous != candidate and max(candidate, previous) / min(candidate, previous) >= \
            _threshold(db, 'quality_quantity_ratio', 10, 2, 1000):
        row.quantity = None
        proposed = {'quantity': candidate}
        existing = db.scalars(select(SupplierOfferChange).where(
            SupplierOfferChange.source == row.source, SupplierOfferChange.external_id == row.external_id,
            SupplierOfferChange.kind == 'quantity_anomaly', SupplierOfferChange.state == 'pending')).all()
        same = next((issue for issue in existing if issue.after == proposed and issue.before and
                     issue.before['last_quantity'] == previous), None)
        if same is None:
            record(db, row.source, row.external_id, 'quantity_anomaly', now, before=snapshot(row), after=proposed,
                   details={'reason': 'quantity_changed'}, pending=True)
        elif as_utc(same.observed_at) < now:
            same.observed_at = now
        return True
    row.last_quantity, row.last_quantity_at = candidate, now
    return False


def _row_keys(rows: list[CompetitorOffer]) -> list[tuple[str, str]]:
    return sorted((row.id, as_utc(row.seen_at).isoformat()) for row in rows)


def _fingerprint(rows: list[CompetitorOffer]) -> str:
    return hashlib.sha256(json.dumps(_row_keys(rows), separators=(',', ':')).encode()).hexdigest()


def _mass_threshold(db: Session, affected: int, total: int) -> bool:
    return affected >= _threshold(db, 'quality_min_rows', 10, 2, 10000) and total > 0 and \
        affected / total >= _threshold(db, 'quality_loss_ratio', .35, .05, 1)


def web_observation():
    return or_(CompetitorOffer.integration.is_(None), CompetitorOffer.integration == 'public_web')


def _mass_issue(db: Session, source: str, kind: str, now: datetime, rows: list[CompetitorOffer], *,
                details: dict[str, Any]) -> None:
    proposed = {**details, 'count': len(rows), 'fingerprint': _fingerprint(rows)}
    db.flush()
    exists = db.scalars(select(SupplierOfferChange).where(SupplierOfferChange.source == source,
                        SupplierOfferChange.kind == kind, SupplierOfferChange.state == 'pending')).all()
    if not any(issue.details.get('fingerprint') == proposed['fingerprint'] for issue in exists):
        record(db, source, None, kind, now, details=proposed, pending=True)


def block_withdrawals(db: Session, source: str, rows: list[CompetitorOffer], now: datetime,
                      run_started: datetime | None = None, *, record_issue: bool = True) -> bool:
    if not rows:
        return False
    total = db.scalar(select(func.count()).select_from(CompetitorOffer).where(CompetitorOffer.source == source)) or 0
    already = 0
    if run_started is not None:
        already = db.scalar(select(func.count()).select_from(SupplierOfferChange).where(
            SupplierOfferChange.source == source, SupplierOfferChange.kind == 'withdrawn',
            SupplierOfferChange.state == 'applied', SupplierOfferChange.observed_at >= run_started)) or 0
    if not _mass_threshold(db, len(rows) + already, total + already):
        return False
    if record_issue:
        _mass_issue(db, source, 'mass_withdrawal', now, rows,
                    details={'reason': 'mass_negative_stock', 'row_ids': sorted(row.id for row in rows),
                             'source_rows': total, 'earlier_withdrawals': already})
    return True


def block_disappearance(db: Session, source: str, rows: list[CompetitorOffer], now: datetime,
                        started: datetime) -> bool:
    if not rows:
        return False
    total = db.scalar(select(func.count()).select_from(CompetitorOffer).where(
        CompetitorOffer.source == source, web_observation())) or 0
    if len(rows) != total and not _mass_threshold(db, len(rows), total):
        return False
    _mass_issue(db, source, 'catalog_anomaly', now, rows,
                details={'reason': 'empty_or_mass_disappearance', 'started_at': as_utc(started).isoformat(),
                         'source_rows': total})
    return True


def invalid_rows(db: Session, source: str, ids: list[str], now: datetime, reason: str) -> None:
    details = {'reason': reason, 'count': len(ids), 'sample_ids': sorted(set(ids))[:20]}
    db.flush()
    existing = db.scalars(select(SupplierOfferChange).where(SupplierOfferChange.source == source,
                        SupplierOfferChange.kind == 'invalid_offer', SupplierOfferChange.state == 'pending')).all()
    if not any(issue.details == details for issue in existing):
        record(db, source, None, 'invalid_offer', now, details=details, pending=True)


def remove(db: Session, row: CompetitorOffer, kind: str, now: datetime) -> None:
    state = 'unavailable' if kind == 'withdrawn' else 'missing' if kind == 'missing' else 'stale'
    record(db, row.source, row.external_id, kind, now, before=snapshot(row), after={'availability': state})
    db.delete(row)


def change_view(row: SupplierOfferChange) -> dict[str, Any]:
    return {'id': row.id, 'source': row.source, 'external_id': row.external_id, 'kind': row.kind,
            'state': row.state, 'observed_at': _iso(row.observed_at), 'before': row.before, 'after': row.after,
            'details': row.details, 'resolved_at': _iso(row.resolved_at), 'resolved_by': row.resolved_by}


def resolve_issue(db: Session, issue_id: str, approve: bool, actor: str, now: datetime) -> dict[str, Any]:
    """Apply exactly the reviewed observation only while its preconditions still hold or dismiss the issue."""
    from app.catalog import competitors

    issue = db.scalar(select(SupplierOfferChange).where(SupplierOfferChange.id == issue_id).with_for_update())
    if issue is None or issue.state != 'pending':
        raise ValueError('Отклонение отсутствует или уже обработано')
    if approve:
        if issue.kind in ('price_anomaly', 'quantity_anomaly'):
            row = db.scalar(select(CompetitorOffer).where(CompetitorOffer.source == issue.source,
                            CompetitorOffer.external_id == issue.external_id).with_for_update())
            is_price = issue.kind == 'price_anomaly'
            keys = ('offer_id', 'brand_name', 'catalog_number', 'cas', 'pack', 'price' if is_price else 'last_quantity')
            confirmed_at = (row.price_at if is_price else row.last_quantity_at) if row is not None else None
            if row is None or not issue.before or not issue.after or any(
                    snapshot(row).get(key) != issue.before.get(key) for key in keys) or \
                    confirmed_at and as_utc(confirmed_at) > as_utc(issue.observed_at):
                raise ValueError('Предложение изменилось после проверки. Получите актуальные данные.')
            before = snapshot(row)
            if is_price:
                candidate_price = price_value(issue.after.get('price'))
                if candidate_price is None:
                    raise ValueError('Цена не прошла проверку')
                row.price, row.price_amount, row.price_currency = candidate_price
                row.price_at = issue.observed_at
            else:
                candidate_quantity = issue.after.get('quantity')
                if type(candidate_quantity) is not int or not 0 < candidate_quantity <= 2_147_483_647:
                    raise ValueError('Количество не прошло проверку')
                row.last_quantity, row.last_quantity_at = candidate_quantity, issue.observed_at
                evidence_at = min(as_utc(row.seen_at), as_utc(row.stock_updated_at)) if row.stock_updated_at \
                    else as_utc(row.seen_at)
                if evidence_at == as_utc(issue.observed_at):
                    row.quantity = candidate_quantity
            record(db, row.source, row.external_id, 'updated', now, before=before, after=snapshot(row),
                   details={'review_id': issue.id})
        elif issue.kind in ('mass_withdrawal', 'catalog_anomaly'):
            query = select(CompetitorOffer).where(CompetitorOffer.source == issue.source)
            if issue.kind == 'mass_withdrawal':
                query = query.where(CompetitorOffer.id.in_(issue.details['row_ids']))
            else:
                query = query.where(CompetitorOffer.seen_at < datetime.fromisoformat(issue.details['started_at']),
                                    web_observation())
            rows = list(db.scalars(query.with_for_update()))
            if _fingerprint(rows) != issue.details['fingerprint']:
                raise ValueError('Набор предложений изменился. Получите актуальные данные перед подтверждением.')
            products = {row.product_id for row in rows if row.product_id}
            for row in rows:
                remove(db, row, 'withdrawn' if issue.kind == 'mass_withdrawal' else 'missing', now)
            db.flush()
            competitors._refresh_flags(db, now, products)
        else:
            raise ValueError('Исправьте источник и получите новые проверенные данные')
    issue.state = 'approved' if approve else 'rejected'
    issue.resolved_at, issue.resolved_by = now, actor[:250]
    db.flush()
    return change_view(issue)

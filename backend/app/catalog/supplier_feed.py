"""Import operator-authorized supplier CSV, JSON or XLSX using an explicit column mapping.

The input is a partial observation, never a complete warehouse snapshot. A preview executes the same validation
and DB changes in a rolled-back savepoint. No public catalog record or sales price is modified by this import.
"""

import argparse
import json
import math
import re
import zipfile
from collections.abc import Iterator
from dataclasses import dataclass, replace
from datetime import datetime
from itertools import batched
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.catalog import assortment_review, competitors, stock_quality, stock_scheduler
from app.catalog.importer.reader import UnreadableFile, read_rows
from app.catalog.models import CompetitorOffer, SupplierFeedObservation
from app.catalog.normalize import brand_key, clean_spaces, compact, parse_cas, parse_pack
from app.catalog.stock_sources.base import Offer, Page
from app.core.db import SessionLocal, as_utc, utcnow

MAX_BYTES = 10 * 1024 * 1024
MAX_ROWS = 10000
REQUIRED = ('external_id', 'manufacturer', 'article', 'name', 'url', 'availability', 'observed_at')
OPTIONAL = ('pack', 'cas', 'quantity', 'price', 'currency', 'price_unit', 'vat', 'warehouse', 'lead_time',
            'brand', 'category', 'subcategory', 'description', 'characteristics', 'formula', 'grade', 'purity',
            'concentration', 'country', 'standard', 'packaging_type', 'unit', 'minimum_order', 'images',
            'documents', 'certificates', 'safety_data', 'price_tiers')
FIELDS = (*REQUIRED, *OPTIONAL)
POSITIVE = {'in_stock', 'limited'}
NEGATIVE = {'out_of_stock', 'on_order', 'expected', 'discontinued'}
UNKNOWN = {'unknown', 'stale', 'unavailable'}
STATUS_LABELS = {'в наличии': 'in_stock', 'ограниченное количество': 'limited', 'нет в наличии': 'out_of_stock',
                 'под заказ': 'on_order', 'ожидается поступление': 'expected', 'уточнить': 'unknown',
                 'наличие необходимо уточнить': 'unknown', 'информация устарела': 'stale',
                 'не удалось получить информацию': 'unavailable', 'снят с продажи': 'discontinued'}


@dataclass(frozen=True)
class FeedRow:
    raw: dict[str, Any]
    normalized: dict[str, Any]
    stamp: datetime
    offer: Offer


def _mapping(path: Path | None) -> dict[str, str]:
    if path is None:
        return {key: key for key in FIELDS}
    if path.stat().st_size > 32_000:
        raise ValueError('Файл сопоставления столбцов слишком большой')
    data = json.loads(path.read_text(encoding='utf-8-sig'))
    if not isinstance(data, dict) or set(data) - set(FIELDS) or not set(REQUIRED) <= set(data) or any(
            not isinstance(value, str) or not value.strip() for value in data.values()) or \
            len(set(data.values())) != len(data):
        raise ValueError('Проверьте явное сопоставление обязательных столбцов')
    return data


def _records(path: Path, mapping: dict[str, str]) -> Iterator[dict[str, Any]]:
    if path.stat().st_size > MAX_BYTES:
        raise ValueError('Файл превышает лимит 10 МиБ')
    suffix = path.suffix.casefold()
    if suffix == '.json':
        data = json.loads(path.read_text(encoding='utf-8-sig'))
        if not isinstance(data, list) or not all(isinstance(row, dict) for row in data):
            raise ValueError('Ожидается JSON-массив записей')
        for row in data:
            if not all(mapping[field] in row for field in REQUIRED):
                raise ValueError('В записи отсутствуют обязательные поля')
            yield {field: row.get(column) for field, column in mapping.items() if column in row}
        return
    if suffix == '.xlsx':
        with zipfile.ZipFile(path) as archive:
            members = archive.infolist()
            if len(members) > 256 or sum(part.file_size for part in members) > 64 * 1024 * 1024 or any(
                    part.file_size > 32 * 1024 * 1024 or part.flag_bits & 1 for part in members):
                raise ValueError('Превышен лимит распакованного XLSX или файл зашифрован')
    elif suffix not in ('.csv', '.tsv'):
        raise ValueError('Поддерживаются CSV, TSV, JSON и XLSX')
    rows = read_rows(path)
    headers = next(rows, [])
    if len(headers) != len(set(headers)) or not all(mapping[field] in headers for field in REQUIRED):
        raise ValueError('Обязательные столбцы отсутствуют или повторяются')
    indexes = {field: headers.index(column) for field, column in mapping.items() if column in headers}
    for row in rows:
        if not any(value is not None and value != '' for value in row):
            continue
        if len(row) > len(headers):
            raise ValueError('Строка содержит лишние столбцы')
        yield {field: row[index] if index < len(row) else None for field, index in indexes.items()}


def _text(value: Any, *, limit: int = 2000) -> str:
    if value is None:
        return ''
    if not isinstance(value, (str, int, float)) or isinstance(value, bool):
        raise ValueError('Ожидается текстовое или числовое значение')
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError('Неконечное числовое значение')
    label = clean_spaces(str(value))
    if len(label) > limit:
        raise ValueError('Слишком длинное значение')
    return label


def normalize(source: str, raw: dict[str, Any], now: datetime) -> FeedRow:
    values = {field: _text(value, limit=8000 if field in ('description', 'characteristics') else 2000)
              for field, value in raw.items()}
    if any(not values.get(field) for field in REQUIRED):
        raise ValueError('Обязательное поле пустое')
    stamp = datetime.fromisoformat(values['observed_at'])
    if stamp.tzinfo is None or as_utc(stamp) > now:
        raise ValueError('Дата наблюдения должна иметь часовой пояс и не быть в будущем')
    stamp = as_utc(stamp)
    status = values['availability'].casefold()
    status = STATUS_LABELS.get(status, status)
    if status not in POSITIVE | NEGATIVE | UNKNOWN:
        raise ValueError('Неизвестный статус наличия')
    quantity = None
    if label := values.get('quantity'):
        if not re.fullmatch(r'\d{1,10}', label) or int(label) > 2_147_483_647:
            raise ValueError('Количество упаковок должно быть целым неотрицательным числом')
        quantity = int(label)
        if status in POSITIVE and quantity == 0 or status in NEGATIVE and quantity > 0:
            raise ValueError('Количество противоречит явному статусу наличия')
    cas, invalid = parse_cas(values.get('cas'))
    if invalid:
        raise ValueError('Некорректный CAS')
    price = values.get('price') or None
    currency = values.get('currency') or None
    if currency and not re.fullmatch(r'[A-Z]{3}', currency.upper()):
        raise ValueError('Валюта должна быть указана кодом ISO из трёх букв')
    if price and currency and re.fullmatch(r'[\d., ]+', price):
        price = f'{price} {currency.upper()}'
    parsed = stock_quality.price_value(price)
    if price and parsed is None:
        raise ValueError('Цена не является однозначной положительной суммой или ценой по запросу')
    if parsed and currency and parsed[2] and parsed[2] != currency.upper():
        raise ValueError('Цена и валюта противоречат друг другу')
    pack = values.get('pack') or None
    offer = Offer(values['external_id'], values['manufacturer'], values['article'], values['name'], values['url'],
                  cas=cas, pack=pack, quantity=quantity, price=price, stock_updated_at=stamp,
                  review_only=not bool(pack and parse_pack(pack)))
    if len(offer.brand_name) > 250 or len(offer.name) > 500 or not competitors._valid_offer(source, offer, allow_zero=True):
        raise ValueError('Некорректна идентичность или адрес позиции поставщика')
    data: dict[str, Any] = {field: value for field, value in values.items() if value}
    data.update(availability=status, observed_at=stamp.isoformat(), cas=cas, quantity=quantity,
                price=parsed[0] if parsed else None, price_amount=str(parsed[1]) if parsed and parsed[1] else None,
                currency=parsed[2] if parsed else currency.upper() if currency else None,
                manufacturer_key=brand_key(offer.brand_name), article_key=compact(offer.catalog_number))
    return FeedRow(raw, data, stamp, offer)


def load(path: Path, source: str, now: datetime, mapping: Path | None = None) -> list[FeedRow]:
    records, seen = [], set()
    for number, raw in enumerate(_records(path, _mapping(mapping)), 1):
        try:
            if number > MAX_ROWS:
                raise ValueError('Превышен лимит 10 000 строк')
            row = normalize(source, raw, now)
            if row.offer.external_id in seen:
                raise ValueError('Повтор внешнего ID')
            seen.add(row.offer.external_id)
            records.append(row)
        except (ValueError, TypeError) as exc:
            raise ValueError(f'Запись {number}: {exc}') from None
    if not records:
        raise ValueError('Пустой файл не применяется')
    return records


def _confirmed_values(current: dict[str, Any], old: dict[str, Any] | None) -> dict[str, Any]:
    previous = old or {}
    result = dict(current)
    stamp = current['observed_at']
    if current['availability'] in POSITIVE | NEGATIVE:
        result.update(last_confirmed_availability=current['availability'], availability_at=stamp)
    else:
        result.update(last_confirmed_availability=previous.get('last_confirmed_availability'),
                      availability_at=previous.get('availability_at'))
    if current['quantity'] is not None:
        result.update(last_quantity=current['quantity'], quantity_at=stamp)
    else:
        result.update(last_quantity=previous.get('last_quantity'), quantity_at=previous.get('quantity_at'))
    if current['price'] is not None:
        result['price_at'] = stamp
    else:
        result.update({key: previous.get(key) for key in ('price', 'price_amount', 'currency', 'price_at')})
    return result


def _apply(db: Session, source: str, rows: list[FeedRow], now: datetime, *, stage_catalog: bool) -> dict[str, Any]:
    if source not in competitors.authorized_feed_sources(db):
        raise ValueError('Включите разрешённую выгрузку этого поставщика в настройках')
    keys = [row.offer.external_id for row in rows]
    observations = {item.external_id: item for item in db.scalars(select(SupplierFeedObservation).where(
        SupplierFeedObservation.source == source, SupplierFeedObservation.external_id.in_(keys)).with_for_update())}
    live = {item.external_id: item for item in db.scalars(select(CompetitorOffer).where(
        CompetitorOffer.source == source, CompetitorOffer.external_id.in_(keys)).with_for_update())}
    cutoff = max(now - competitors.fresh_delta(db), competitors.evidence_floors(db).get(source, now - competitors.fresh_delta(db)))
    counts = dict.fromkeys(('observed', 'unchanged', 'older', 'positive', 'negative', 'matched', 'quality_issues'), 0)
    positives, negatives, candidates = [], [], []
    for row in rows:
        key, status = row.offer.external_id, row.normalized['availability']
        prior = observations.get(key)
        existing = live.get(key)
        if prior and row.stamp < as_utc(prior.observed_at):
            counts['older'] += 1
            continue
        if prior and (prior.normalized['manufacturer_key'], prior.normalized['article_key']) != (
                row.normalized['manufacturer_key'], row.normalized['article_key']):
            raise ValueError(f'ID {key}: изменился производитель или артикул')
        if prior:
            previous_cas, previous_pack = prior.normalized.get('cas'), prior.normalized.get('pack')
            current_pack = row.normalized.get('pack')
            if previous_cas and row.offer.cas and previous_cas != row.offer.cas or previous_pack and current_pack and (
                    competitors._pack_size(previous_pack) or compact(previous_pack)) != (
                    competitors._pack_size(current_pack) or compact(current_pack)):
                raise ValueError(f'ID {key}: противоречивый CAS или фасовка')
        if stage_catalog and row.stamp > cutoff and not row.offer.review_only and status not in (
                'discontinued', 'unavailable', 'stale'):
            candidates.append(assortment_review.Candidate(source, row.offer.url, row.offer.brand_name,
                                                          row.offer.catalog_number, row.offer.name, row.offer.pack,
                                                          row.offer.cas))
        if prior and row.stamp == as_utc(prior.observed_at):
            if prior.raw != row.raw:
                raise ValueError(f'ID {key}: разные данные с одной датой наблюдения')
            counts['unchanged'] += 1
            continue
        before = prior.normalized if prior else None
        if prior is None:
            prior = SupplierFeedObservation(source=source, external_id=key)
            db.add(prior)
        prior.observed_at, prior.recorded_at = row.stamp, now
        prior.raw, prior.normalized = row.raw, _confirmed_values(row.normalized, before)
        counts['observed'] += 1
        timestamps = {'observed_at', 'availability_at', 'quantity_at', 'price_at'}
        if before is None or {k: v for k, v in before.items() if k not in timestamps} != {
                k: v for k, v in prior.normalized.items() if k not in timestamps}:
            stock_quality.record(db, source, key, 'feed_observation', now, before=before,
                                 after={**prior.normalized, 'original': row.raw}, details={'integration': 'authorized_feed'})
        previous_stock = None
        if existing:
            previous_stock = as_utc(existing.stock_updated_at or existing.seen_at)
            if existing.integration != 'authorized_feed':
                previous_stock = max(previous_stock, as_utc(existing.seen_at))
        if row.stamp <= cutoff or previous_stock and row.stamp <= previous_stock:
            continue
        if status in POSITIVE:
            positives.append(row.offer)
        elif status in NEGATIVE and existing and competitors._identity_agrees(existing, row.offer):
            negatives.append(replace(row.offer, quantity=0))
    brands = competitors.Brands(db)
    for offers in [negatives, *batched(positives, 200, strict=False)]:
        if not offers:
            continue
        page = Page(offers=list(offers))
        kept, hits = competitors.save_page(db, source, page, brands, now, run_started=now, integration='authorized_feed')
        counts['positive'] += kept
        counts['matched'] += hits
        counts['quality_issues'] += int(bool(page.incomplete))
        if offers is negatives and not page.incomplete:
            counts['negative'] += len(negatives)
    moderation = assortment_review.ingest(db, candidates, apply=True, all_registered=True) if candidates else None
    db.flush()
    return {'rows': len(rows), **counts, 'moderation': moderation}


def import_feed(db: Session, source: str, rows: list[FeedRow], now: datetime,
                *, apply: bool = False, stage_catalog: bool = False) -> dict[str, Any]:
    if apply:
        return {'applied': True, **_apply(db, source, rows, now, stage_catalog=stage_catalog)}
    savepoint = db.begin_nested()
    try:
        return {'applied': False, **_apply(db, source, rows, now, stage_catalog=stage_catalog)}
    finally:
        savepoint.rollback()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('file', type=Path)
    parser.add_argument('--source', choices=sorted(competitors.META), required=True)
    parser.add_argument('--mapping', type=Path)
    parser.add_argument('--stage-catalog', action='store_true')
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    now = utcnow()
    try:
        rows = load(args.file, args.source, now, args.mapping)
        with stock_scheduler.turn_lock(SessionLocal) as acquired:
            if not acquired:
                raise ValueError('Сборщик занят другой задачей. Повторите импорт позже.')
            with SessionLocal.begin() as db:
                report = import_feed(db, args.source, rows, now, apply=args.apply, stage_catalog=args.stage_catalog)
    except (ValueError, OSError, UnreadableFile, zipfile.BadZipFile) as exc:
        raise SystemExit(str(exc)) from None
    print(json.dumps(report, ensure_ascii=False, default=str))
    if args.apply:
        from app.core import storefront

        storefront.revalidate_catalog()


if __name__ == '__main__':
    import app.models  # noqa: F401

    main()

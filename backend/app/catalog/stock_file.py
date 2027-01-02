"""Operator-only fallback for a dated, supplier-confirmed warehouse CSV on stdin.

The legacy Chimmed format remains accepted. An optional price label is private and uses the same anomaly gate
as HTTP observations. No new identity, URL or product may be introduced; missing rows are not negatives.
"""

import argparse
import csv
import json
import re
import sys
from collections.abc import Iterator
from datetime import datetime
from typing import TextIO

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.catalog import competitors, stock_quality
from app.catalog.models import CompetitorOffer
from app.core.db import SessionLocal, as_utc, utcnow

HEADER = ['id', 'manufacturer', 'article', 'pack', 'quantity', 'updated_at']
SOURCE = 'chimmed'


def _bounded(stream: TextIO) -> Iterator[str]:
    total = 0
    while line := stream.readline(10_001):
        total += len(line)
        if len(line) > 10_000 or total > 10_000_000:
            raise ValueError('Файл превышает лимит размера')
        yield line


def apply_file(db: Session, stream: TextIO, *, apply: bool, now: datetime, source: str = SOURCE) -> dict[str, int]:
    if not competitors.enabled() or source not in competitors.stock_sources(db):
        raise ValueError('Проверка выбранного поставщика отключена')
    reader = csv.reader(_bounded(stream), delimiter=';', strict=True)
    header = next(reader, [])
    header = [header[0].lstrip('\ufeff'), *header[1:]] if header else []
    if header not in (HEADER, HEADER + ['price']):
        raise ValueError('Ожидаются столбцы ' + ';'.join(HEADER) + ' (необязательно ;price)')
    cutoff = now - competitors.fresh_delta(db)
    floor = competitors.evidence_floors(db).get(source, cutoff)
    data: dict[str, tuple[str, str, str, int, datetime, str | None]] = {}
    for line, row in enumerate(reader, 2):
        if len(row) != len(header) or len(data) >= 20000:
            raise ValueError(f'Строка {line}. Проверьте число столбцов и лимит 20 000 строк')
        key, maker, article, pack, raw_count, raw_stamp = (value.strip() for value in row[:6])
        price = row[6].strip() or None if len(header) == 7 else None
        id_pattern = '[0-9]{1,20}' if source == SOURCE else '[A-Za-z0-9_.:-]{1,100}'
        if not re.fullmatch(id_pattern, key) or key in data or not all((maker, article, pack)) or \
                len(maker) > 250 or len(article) > 150 or len(pack) > 120:
            raise ValueError(f'Строка {line}. Неполные данные или повтор ID')
        if not re.fullmatch('[0-9]{1,10}', raw_count) or int(raw_count) > 2_147_483_647:
            raise ValueError(f'Строка {line}. Нужно явное количество доступных упаковок')
        observed = datetime.fromisoformat(raw_stamp)
        if observed.tzinfo is None or not cutoff < observed <= now or observed < floor:
            raise ValueError(f'Строка {line}. Проверьте дату и часовой пояс подтверждения поставщика')
        if price and stock_quality.price_value(price) is None:
            raise ValueError(f'Строка {line}. Проверьте цену')
        data[key] = maker, article, pack, int(raw_count), as_utc(observed), price
    if not data:
        raise ValueError('Файл не содержит остатков')
    query = select(CompetitorOffer).where(CompetitorOffer.source == source,
                                         CompetitorOffer.external_id.in_(data)).order_by(CompetitorOffer.id)
    rows = db.scalars(query.with_for_update() if apply else query).all()
    updates = []
    unchanged = 0
    for offer in rows:
        maker, article, pack, count, stamp, price = data[offer.external_id]
        if (maker, article, pack) != (offer.brand_name, offer.catalog_number, offer.pack):
            raise ValueError(f'ID {offer.external_id}. Изменились производитель, артикул или фасовка')
        if not (offer.identity_confirmed and offer.product_id and offer.packaging_id):
            continue
        if stamp <= as_utc(offer.seen_at):
            unchanged += 1
            continue
        updates.append((offer, count, stamp, price))
    # Re-run the public match rules. A stale link alone cannot authorize attaching stock to another pack.
    brands = competitors.Brands(db)
    verified = []
    for pos in range(0, len(updates), 200):
        batch = updates[pos:pos + 200]
        candidates = [(competitors.Offer(o.external_id, o.brand_name, o.catalog_number, o.name, o.url,
                                        pack=o.pack, cas=o.cas), brands.find(o.brand_name) or '')
                      for o, _, _, _ in batch]
        matches = competitors.match(db, candidates)
        for index, (offer, count, stamp, price) in enumerate(batch):
            if count and matches.get(index) != (offer.product_id, offer.packaging_id):
                continue
            verified.append((offer, count, stamp, price))
    negative = [offer for offer, count, _, _ in verified if not count]
    blocked = stock_quality.block_withdrawals(db, source, negative, now, record_issue=apply)
    report = {'rows': len(data), 'available': sum(count > 0 for _, count, _, _ in verified),
              'withdrawn': 0 if blocked else len(negative), 'already_checked': unchanged,
              'unmatched': len(data) - len(verified) - unchanged, 'blocked_withdrawals': len(negative) if blocked else 0,
              'price_anomalies': 0, 'quantity_anomalies': 0}
    if apply:
        products = {offer.product_id for offer, _, _, _ in verified if offer.product_id}
        for offer, count, stamp, price in verified:
            if count == 0:
                if not blocked:
                    stock_quality.remove(db, offer, 'withdrawn', stamp)
            else:
                before = stock_quality.snapshot(offer)
                report['quantity_anomalies'] += int(stock_quality.set_quantity(db, offer, count, stamp))
                offer.seen_at, offer.stock_updated_at = stamp, stamp
                report['price_anomalies'] += int(stock_quality.set_price(db, offer, price, stamp))
                after = stock_quality.snapshot(offer)
                if stock_quality.material(before) != stock_quality.material(after):
                    stock_quality.record(db, source, offer.external_id, 'updated', stamp, before=before, after=after,
                                         details={'integration': 'authorized_csv'})
        db.flush()
        competitors._refresh_flags(db, now, products)
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description='Проверить подтверждённые остатки поставщика из CSV')
    parser.add_argument('--source', choices=sorted(competitors.META), default=SOURCE,
                        help='код источника, по умолчанию chimmed')
    parser.add_argument('--apply', action='store_true', help='записать остатки, по умолчанию только сверка')
    args = parser.parse_args()
    try:
        with SessionLocal.begin() as db:
            result = apply_file(db, sys.stdin, apply=args.apply, now=utcnow(), source=args.source)
    except (ValueError, csv.Error) as exc:
        raise SystemExit(str(exc)) from None
    print(json.dumps({'applied': args.apply, **result}))
    if args.apply and (result['available'] or result['withdrawn']):
        from app.core import storefront

        storefront.revalidate_catalog()


if __name__ == '__main__':
    main()

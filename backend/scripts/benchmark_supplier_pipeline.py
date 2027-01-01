"""Local synthetic stock pipeline benchmark, isolated in a temporary in-memory SQLite database."""

import argparse
import json
import resource
import sys
import time
from datetime import timedelta
from itertools import batched

from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker

import app.models  # noqa: F401
from app.catalog import competitors
from app.catalog.models import Brand, CompetitorOffer, Packaging, Product, SupplierOfferChange
from app.catalog.stock_sources.base import Offer, Page
from app.core.db import Base, utcnow


def run(count: int) -> dict:
    engine = create_engine('sqlite+pysqlite:///:memory:')
    Base.metadata.create_all(engine)
    sessions = sessionmaker(engine)
    with sessions.begin() as db:
        brand = Brand(name='QA benchmark brand', slug='qa-benchmark')
        db.add(brand)
        db.flush()
        for number in range(count):
            article = f'QA{number:07d}'
            product = Product(brand_id=brand.id, catalog_number=article, catalog_number_norm=article.lower(),
                              name_en=f'Benchmark item {number}', slug=f'qa-{number}', status='published')
            db.add(product)
            db.flush()
            db.add(Packaging(product_id=product.id, key='1-g', label_ru='1 г', label_en='1 g', amount=1, unit='g'))
    source = 'chimmed'
    offers = [Offer(str(number), 'QA benchmark brand', f'QA{number:07d}', f'Benchmark item {number}',
                    'https://chimmed-new.ru/products/storage', pack='1 g', quantity=5, price='100 RUB')
              for number in range(count)]
    now = utcnow()
    results = []
    for label, stamp in (('initial', now), ('repeat', now + timedelta(minutes=1))):
        started, cpu_started = time.perf_counter(), time.process_time()
        matched = 0
        for batch in batched(offers, 200, strict=False):
            with sessions.begin() as db:
                _kept, hits = competitors.save_page(db, source, Page(offers=list(batch)), competitors.Brands(db), stamp)
                matched += hits
        elapsed = time.perf_counter() - started
        with sessions() as db:
            results.append({'pass': label, 'duration_seconds': round(elapsed, 3), 'rows_per_second': round(count / elapsed),
                            'cpu_seconds': round(time.process_time() - cpu_started, 3), 'matched': matched,
                            'offers': db.scalar(select(func.count()).select_from(CompetitorOffer)),
                            'history': db.scalar(select(func.count()).select_from(SupplierOfferChange))})
    memory = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    engine.dispose()
    return {'engine': 'sqlite in-memory', 'synthetic': True, 'input_rows': count, 'batch_rows': 200,
            'peak_rss_mib': round(memory / (1024 * 1024 if sys.platform == 'darwin' else 1024), 2),
            'passes': results}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--rows', type=int, default=1000)
    args = parser.parse_args()
    if not 1 <= args.rows <= 10000:
        parser.error('rows must be 1..10000')
    print(json.dumps(run(args.rows), indent=2))


if __name__ == '__main__':
    main()

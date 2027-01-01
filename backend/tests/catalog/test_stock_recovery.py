from datetime import timedelta
from io import StringIO
from typing import Any

import httpx
import pytest
from sqlalchemy import select

from app.catalog import competitors, stock_file, stock_refresh
from app.catalog.models import CompetitorOffer
from app.catalog.settings import get_setting, set_setting
from app.catalog.stock_availability import offer_view
from app.catalog.stock_sources import labteh
from app.catalog.stock_sources.base import PublicClient
from app.catalog.stock_sources.html import identity
from app.core.config import settings
from app.core.db import as_utc, utcnow
from tests.catalog.test_chimmed_actual_stock import offer, product


def test_file_cannot_relabel_or_rejuvenate_offers_and_dry_run_writes_nothing(sessions, monkeypatch):
    monkeypatch.setattr(settings, 'competitor_stock_enabled', True)
    now = utcnow()
    with sessions.begin() as db:
        item = product(db)
        competitors.save(db, 'chimmed', [offer()], competitors.Brands(db), now - timedelta(days=12))
        competitors.settle(db, now, [], now)
        assert not item.supplier_stock
        old = db.scalars(select(CompetitorOffer)).one()
        stamp = now - timedelta(hours=5)

        def run(at=stamp, *, count='3', pack='100 г', apply=True, duplicate=False):
            row = f'16914295;neoFroxx;2028GR100;{pack};{count};{at.isoformat()}\n'
            contents = ';'.join(stock_file.HEADER) + '\n' + row * (2 if duplicate else 1)
            return stock_file.apply_file(db, StringIO(contents), apply=apply, now=now)

        assert run(apply=False)['available'] == 1
        invalid: list[dict[str, Any]] = [{'count': '-1'}, {'pack': '50 г'}, {'at': now + timedelta(minutes=1)},
                                         {'at': now - timedelta(hours=6)}, {'at': now.replace(tzinfo=None)},
                                         {'duplicate': True}]
        for fields in invalid:
            with pytest.raises(ValueError):
                run(**fields)
        assert not item.supplier_stock and old.quantity is None
        assert run()['available'] == 1
        assert item.supplier_stock and old.quantity == 3
        assert as_utc(item.supplier_stock_until) == now + timedelta(hours=1)
        assert run()['already_checked'] == 1
        assert run(now, count='0')['withdrawn'] == 1
        assert not item.supplier_stock and not db.scalar(select(CompetitorOffer))


def test_chimmed_canonical_links_and_empty_directory():
    origin = competitors.CHIMMED
    for value in ('item', '/products/item/', '/products/item-id=42', origin + '/products/item-id=42?test'):
        assert competitors.chimmed_link(value, '42') == origin + '/products/item-id=42'
    for value in ('/products/item-id=55', 'https://other.test/abc', '', '//other.test/abc'):
        assert competitors.chimmed_link(value, '42') == origin + '/products/storage'
    with pytest.raises(competitors.ParseChanged):
        competitors.chimmed_manufacturers("""<section data-letters-and-manufactors='{}'>""")
    assert competitors.chimmed_manufacturers(
        '<div data-letters-and-manufactors="{&quot;M&quot;:[[&quot;Merck&quot;]]}">') == ['Merck']


@pytest.mark.parametrize('code', [404, 410])
def test_missing_detail_link_is_hidden_without_renewing_and_recovers(sessions, monkeypatch, code):
    monkeypatch.setattr(settings, 'competitor_stock_enabled', True)
    monkeypatch.setattr(competitors, 'pause', lambda _: None)
    url = labteh.START + 'sample/'
    key = identity(url, '62840', '100 г')
    now = utcnow()
    with sessions.begin() as db:
        set_setting(db, 'competitor_stock', {**get_setting(db, 'competitor_stock'), 'sources': ['labteh']})
        item = product(db)
        item.brand_id = db.scalar(select(competitors.Brand.id))
        db.get(competitors.Brand, item.brand_id).name = 'Sigma-Aldrich'
        item.catalog_number, item.catalog_number_norm = '62840', '62840'
        db.flush()
        competitors.save(db, 'labteh', [competitors.Offer(key, 'Sigma-Aldrich', '62840', 'Sample', url,
                                                          pack='100 г')], competitors.Brands(db), now)
        assert item.supplier_stock
    requests = []

    def answer(request):
        if request.url.path == '/robots.txt':
            return httpx.Response(404)
        requests.append(str(request.url))
        if len(requests) == 1:
            return httpx.Response(code)
        return httpx.Response(200, text="""<h1>Sample, 100 г, Sigma-Aldrich 62840, 2-03708</h1>
            <table><tr><th>Каталожный номер</th><th>Срок поставки</th></tr>
            <tr><td>2-03708</td><td>В наличии</td></tr></table>""")

    monkeypatch.setattr(competitors, 'http_client', lambda: httpx.Client(transport=httpx.MockTransport(answer)))
    result = stock_refresh.turn(sessions)
    assert result is not None and result['sources']['labteh']['broken_links'] == 1
    with sessions.begin() as db:
        row = db.scalars(select(CompetitorOffer)).one()
        assert not offer_view(db, row)['url'] and as_utc(row.seen_at) == now
        set_setting(db, stock_refresh.RESULT_KEY, {})
    stock_refresh.turn(sessions)
    with sessions() as db:
        assert offer_view(db, db.scalars(select(CompetitorOffer)).one())['url'] == url
    assert requests == [url, url]


def test_refresh_canonical_redirect_requires_same_article_and_size(sessions):
    old, new = labteh.START + 'old/', labteh.START + 'new/'

    def answer(request):
        if request.url.path == '/robots.txt':
            return httpx.Response(404)
        if str(request.url) == old:
            return httpx.Response(301, headers={'location': new})
        return httpx.Response(200, text="""<h1>Sample, 100 г, Sigma-Aldrich 62840, 2-03708</h1>
            <table><tr><th>Каталожный номер</th><th>Срок поставки</th></tr>
            <tr><td>2-03708</td><td>В наличии</td></tr></table>""")

    with sessions() as db, httpx.Client(transport=httpx.MockTransport(answer)) as client:
        public = PublicClient(client, labteh.ORIGIN, 'StockCheck', list(labteh.PREFIXES))
        brands = competitors.Brands(db)
        task = {'s': 'labteh', 'url': old, 'expected_ids': [identity(old, '62840', '100 г')]}
        page = stock_refresh.fetch(public, task, brands)
        assert page.offers[0].url == new and page.offers[0].external_id == identity(new, '62840', '100 г')
        assert page.unavailable_ids == task['expected_ids']
        with pytest.raises(competitors.ParseChanged):
            stock_refresh.fetch(public, {**task, 'expected_ids': [identity(old, '62840', '5 г')]}, brands)

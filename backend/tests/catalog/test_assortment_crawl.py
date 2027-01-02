import json

import httpx

from app.catalog import assortment_crawl, competitors
from app.catalog.assortment_sources import chimmed, labteh, laverna


def _client(monkeypatch, handler):
    monkeypatch.setattr(competitors, 'http_client', lambda: httpx.Client(transport=httpx.MockTransport(handler)))
    monkeypatch.setattr(competitors, 'pause', lambda _seconds: None)


def _standard_listing(number: str, next_page: str = '') -> str:
    start = labteh.STARTS['usp'][0]
    return (
        '<table><tr><th>Наименование</th><th>Срок поставки</th></tr>'
        f'<tr><td><a href="{start}{number}/">Стандарт USP {number} Название стандарта (10 мг)</a></td>'
        f'<td>8–10 нед.</td></tr></table>{next_page}'
    )


def test_assortment_resumes_pages_and_observations_from_checkpoint(tmp_path, monkeypatch):
    start = labteh.STARTS['usp'][0]
    page_two = f'{start}?PAGEN_1=2'
    requests = []

    def handle(request):
        requests.append(str(request.url))
        if request.url.path == '/robots.txt':
            return httpx.Response(200, text='User-agent: *\nAllow: /*?PAGEN_\nDisallow: /*?*')
        return httpx.Response(200, text={
            start: _standard_listing('1000408', f'<a href="{page_two}">2</a>'),
            page_two: _standard_listing('1000601', f'<a href="{start}">1</a>'),
        }[str(request.url)])

    _client(monkeypatch, handle)
    checkpoint = tmp_path / 'progress.json'
    partial = assortment_crawl.crawl(checkpoint, ['labteh'], ['usp'], delay=2, limit=1)
    assert partial['pagesRemaining'] == 1
    assert partial['observations'] == 1
    assert partial['sources']['labteh']['state'] == 'paused'
    assert assortment_crawl.load(checkpoint)['pending'][0]['url'] == page_two

    complete = assortment_crawl.crawl(checkpoint, ['labteh'], ['usp'], delay=2)
    assert complete['pagesRemaining'] == 0
    assert complete['observations'] == 2
    assert complete['sources']['labteh']['state'] == 'finished'
    assert complete['sources']['labteh']['pages'] == 2
    assert [row['article'] for row in assortment_crawl.load(checkpoint)['records']] == ['1000408', '1000601']
    assert [url for url in requests if not url.endswith('/robots.txt')] == [start, page_two]


def test_assortment_refusal_is_reported_at_the_right_scope(tmp_path, monkeypatch):
    requests = []
    blocked_page = f'{laverna.START}?PAGEN_1=2'

    def handle(request):
        url = str(request.url)
        requests.append(url)
        if request.url.path == '/robots.txt':
            return httpx.Response(200, text='User-agent: *\nDisallow: /*?PAGEN_' if request.url.host == 'laverna-xxi.ru'
                                  else 'User-agent: *')
        if url == labteh.STARTS['usp'][0]:
            return httpx.Response(403)
        assert url == laverna.START
        return httpx.Response(200, text=f'''
            <div class="item_info">
                <a class="dark_link" href="{laverna.START}26541/">Кофеин аналитический стандарт, 5 фл.</a>
                <div class="preview_text">Caffeine Sigma Reference Standard (Sigma-Aldrich)</div>
                <div class="article_block" data-value="C1778-5VL">Артикул: C1778-5VL</div>
            </div>
            <a href="{blocked_page}">2</a>''')

    _client(monkeypatch, handle)
    result = assortment_crawl.crawl(tmp_path / 'progress.json', ['labteh', 'laverna', 'csdb'],
                                     ['usp', 'sigma-aldrich'], delay=2)
    assert result['pagesRemaining'] == 0
    reports = result['sources']
    assert reports['labteh']['state'] == 'partial'
    assert reports['labteh']['stoppedPages'] == 2
    assert reports['labteh']['issues'][0]['reason'] == '403'
    assert reports['laverna']['state'] == 'partial'
    assert reports['laverna']['observations'] == 1
    assert reports['laverna']['issues'][0]['url'] == blocked_page
    assert reports['laverna']['issues'][0]['reason'] == 'robots_disallow'
    assert reports['csdb']['state'] == 'unsupported'
    assert blocked_page not in requests
    assert all(url not in requests for url in labteh.STARTS['sigma-aldrich'])
    before = len(requests)
    assortment_crawl.crawl(tmp_path / 'progress.json', ['labteh', 'laverna', 'csdb'],
                           ['usp', 'sigma-aldrich'], delay=2, retry_errors=True)
    assert len(requests) == before


def test_assortment_can_resume_after_exhausting_transient_network_retries(tmp_path, monkeypatch):
    available = False
    requests = []

    def handle(request):
        if request.url.path == '/robots.txt':
            return httpx.Response(200, text='User-agent: *')
        requests.append(request.url)
        if not available:
            raise httpx.ConnectError('temporary TLS failure', request=request)
        return httpx.Response(200, text=_standard_listing('1000408'))

    _client(monkeypatch, handle)
    checkpoint = tmp_path / 'network.json'
    first = assortment_crawl.crawl(checkpoint, ['labteh'], ['usp'], delay=2)
    assert first['sources']['labteh']['issues'][0]['retryable']
    assert len(requests) == competitors.ATTEMPTS
    available = True
    recovered = assortment_crawl.crawl(checkpoint, ['labteh'], ['usp'], delay=2, retry_errors=True)
    assert recovered['observations'] == 1
    assert recovered['sources']['labteh']['state'] == 'finished'
    assert len(requests) == competitors.ATTEMPTS + 1


def test_chimmed_crawl_splits_visible_brand_catalogue_and_keeps_back_orders(tmp_path, monkeypatch):
    submitted = []

    def handle(request):
        if request.url.path == '/robots.txt':
            return httpx.Response(200, text='User-agent: *')
        if request.method == 'GET':
            assert str(request.url) == chimmed.catalog_url('edqm')
            return httpx.Response(200, text='<h1 name="manufactor">EDQM</h1>')
        assert request.method == 'POST'
        assert str(request.url) == chimmed.LOAD
        assert request.headers['referer'] == chimmed.catalog_url('edqm')
        body = json.loads(request.content)
        assert body['type'] == 'manufactor'
        assert body['filterManufactor'] == 'EDQM'
        assert body['filterStorage'] is False
        letter, page = body['letter'], body['pagination']['currentPage']
        assert body['pagination']['perPage'] == page
        submitted.append((letter, page))
        total, number = {
            (None, 1): (10, 'A0040000'), ('A', 1): (2, 'A0040000'),
            ('A', 2): (2, 'A0070000'), ('B', 1): (1, 'B0700000'),
        }[(letter, page)]
        return httpx.Response(200, json={
            'totalPages': total, 'currentPage': page, 'filters': {'firstLettersProducts': ['A', 'B']},
            'products': {'list': [{
                'id': 42, 'url': 'reference-standard', 'art_number': number, 'manufactorName': 'EDQM',
                'name': f'Название стандарта {number}', 'storage_product': False, 'packing': '10 мг',
            }]},
        })

    _client(monkeypatch, handle)
    checkpoint = tmp_path / 'progress.json'
    result = assortment_crawl.crawl(checkpoint, ['chimmed'], ['edqm'], delay=2)
    assert submitted == [(None, 1), ('A', 1), ('B', 1), ('A', 2)]
    assert result['sources']['chimmed']['state'] == 'finished'
    assert result['sources']['chimmed']['pages'] == 5
    records = assortment_crawl.load(checkpoint)['records']
    assert {row['article'] for row in records} == {'A0040000', 'A0070000', 'B0700000'}
    assert {row['pack'] for row in records} == {'10 мг'}


def test_assortment_respects_retry_after_across_invocations(tmp_path, monkeypatch):
    from datetime import timedelta

    from app.core.db import utcnow

    requests = []
    available = False

    def handle(request):
        if request.url.path == '/robots.txt':
            return httpx.Response(200, text='User-agent: *')
        requests.append(request.url)
        if not available:
            return httpx.Response(429, headers={'Retry-After': '3600'})
        return httpx.Response(200, text=_standard_listing('1000408'))

    _client(monkeypatch, handle)
    checkpoint = tmp_path / 'cooldown.json'
    first = assortment_crawl.crawl(checkpoint, ['labteh'], ['usp'], delay=2)
    assert first['pagesRemaining'] == 1 and len(requests) == 1
    assert first['sources']['labteh']['lastTemporaryReason'] == '429'
    assortment_crawl.crawl(checkpoint, ['labteh'], ['usp'], delay=2, retry_errors=True)
    assert len(requests) == 1
    state = assortment_crawl.load(checkpoint)
    state['reports']['labteh']['retryAt'] = (utcnow() - timedelta(seconds=1)).isoformat()
    assortment_crawl._save(checkpoint, state)
    available = True
    recovered = assortment_crawl.crawl(checkpoint, ['labteh'], ['usp'], delay=2)
    assert recovered['observations'] == 1 and recovered['pagesRemaining'] == 0 and len(requests) == 2

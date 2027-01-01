"""Public sources obey robots, explicit origins, redirects and refusals without alternate access."""

import httpx
import pytest

from app.catalog.stock_sources.base import PublicClient, Refused, Robots


def test_robots_matches_literal_query_wildcards_and_longest_allow():
    robots = Robots('''User-agent: *
Disallow: /?
Disallow: /*utm*=
Disallow: /wp-
Allow: /wp-content/uploads/
Disallow: /private$
''', 'StockCheck/1.0')
    assert robots.allowed('https://source.test/news/current/')
    assert not robots.allowed('https://source.test/?s=reagent')
    assert not robots.allowed('https://source.test/news/?utm_source=x')
    assert not robots.allowed('https://source.test/wp-admin/')
    assert robots.allowed('https://source.test/wp-content/uploads/stock.pdf')
    assert not robots.allowed('https://source.test/private')
    assert robots.allowed('https://source.test/private-public')


def test_robots_specific_agent_groups_and_allow_ties():
    robots = Robots('''User-agent: *
Disallow: /
User-agent: StockCheck
Disallow: /catalog/
Allow: /catalog/
''', 'Mozilla/5.0 (compatible; StockCheck/1.0)')
    assert robots.allowed('https://source.test/catalog/a/')
    assert robots.allowed('https://source.test/news/')
    assert not Robots('User-agent: *\nDisallow: /\nUser-agent: StockCheck\nDisallow:',
                      'StockCheck').rules


def test_robots_preserves_reserved_percent_encoded_separators():
    robots = Robots('User-agent: *\nDisallow: /catalog/a%2Fb\nDisallow: /catalog/%41', 'StockCheck')
    assert not robots.allowed('https://source.test/catalog/a%2fb')
    assert robots.allowed('https://source.test/catalog/a/b')
    assert not robots.allowed('https://source.test/catalog/A')


@pytest.mark.parametrize('status,body,reason', [
    (403, 'forbidden', '403'), (429, 'slow down', '429'),
    (503, '<form><div class="smartcaptcha"></div></form>', 'captcha'),
    (302, '', 'redirect_requires_review'),
])
def test_refusal_or_redirect_never_follows_another_endpoint(status, body, reason):
    requests = []

    def handle(request):
        requests.append(str(request.url))
        if request.url.path == '/robots.txt':
            return httpx.Response(200, text='User-agent: *\nAllow: /catalog/')
        return httpx.Response(status, text=body, headers={'Location': 'https://elsewhere.test/private'})

    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        public = PublicClient(client, 'https://source.test', 'StockCheck', ['/catalog/'])
        with pytest.raises(Refused, match=reason):
            public.get('https://source.test/catalog/a/')
    assert requests == ['https://source.test/robots.txt', 'https://source.test/catalog/a/']


def test_undeclared_origin_or_path_is_rejected_before_network():
    requests = []

    def handle(request):
        requests.append(str(request.url))
        return httpx.Response(404)

    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        public = PublicClient(client, 'https://source.test', 'StockCheck', ['/catalog/'])
        with pytest.raises(Refused, match='origin_not_allowed'):
            public.get('https://elsewhere.test/catalog/')
        with pytest.raises(Refused, match='path_not_allowed'):
            public.get('https://source.test/account/')
    assert requests == ['https://source.test/robots.txt']


def test_canonical_redirect_rechecks_paths_and_robots_before_following():
    calls = []

    def handle(request):
        calls.append(request.url.path)
        if request.url.path == '/robots.txt':
            return httpx.Response(200, text='User-agent: *\nDisallow: /catalog/closed/')
        if request.url.path == '/catalog/old/':
            return httpx.Response(301, headers={'Location': '/catalog/current/'})
        if request.url.path == '/catalog/blocked/':
            return httpx.Response(308, headers={'Location': '/catalog/closed/'})
        return httpx.Response(200, text='public warehouse')

    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        public = PublicClient(client, 'https://source.test', 'StockCheck', ['/catalog/'])
        assert public.get('https://source.test/catalog/old/').text == 'public warehouse'
        with pytest.raises(Refused, match='robots_disallow'):
            public.get('https://source.test/catalog/blocked/')
    assert calls == ['/robots.txt', '/catalog/old/', '/catalog/current/', '/catalog/blocked/']


def test_same_origin_login_redirect_and_http_200_antibot_are_refused():
    from app.catalog.stock_sources.base import check_answer

    def handle(request):
        if request.url.path == '/robots.txt':
            return httpx.Response(404)
        assert request.url.path == '/catalog/'
        return httpx.Response(301, headers={'Location': '/login/'})

    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        public = PublicClient(client, 'https://source.test', 'StockCheck', ['/catalog/'])
        with pytest.raises(Refused, match='path_not_allowed'):
            public.get('https://source.test/catalog/')
    with pytest.raises(Refused, match='captcha'):
        check_answer(httpx.Response(200, text='<html><script>xhr.open("POST", "/protect980/index.php")</script></html>'))


def test_declared_root_is_not_a_wildcard_for_login_redirects():
    calls = []

    def handle(request):
        calls.append(request.url.path)
        if request.url.path == '/robots.txt':
            return httpx.Response(404)
        return httpx.Response(301, headers={'Location': '/login/'})

    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        public = PublicClient(client, 'https://source.test', 'StockCheck', ['/'])
        with pytest.raises(Refused, match='path_not_allowed'):
            public.get('https://source.test/')
    assert calls == ['/robots.txt', '/']


def test_retry_after_http_date_and_plain_503_are_temporary_but_large_contact_forms_are_not_challenges():
    from datetime import UTC, datetime

    from app.catalog.stock_sources.base import TemporaryUnavailable, check_answer, retry_after_seconds

    response = httpx.Response(503, headers={'Retry-After': 'Wed, 01 Jan 2030 00:01:00 GMT'}, text='unavailable')
    assert retry_after_seconds(response, datetime(2030, 1, 1, tzinfo=UTC)) == 60
    with pytest.raises(TemporaryUnavailable, match='503'):
        check_answer(response)
    ordinary = '<html><form action="/contact/"><div class="smartcaptcha"></div></form>' + 'catalog row ' * 500
    assert check_answer(httpx.Response(200, text=ordinary,
        request=httpx.Request('GET', 'https://supplier.example/catalog/'))).status_code == 200
    with pytest.raises(Refused, match='captcha'):
        check_answer(httpx.Response(403, text='<title>Captcha</title><form><div class="smartcaptcha"></div></form>'))


def test_public_transport_rejects_private_dns_and_pins_public_destination(monkeypatch):
    import socket

    from app.catalog.stock_sources import base

    calls = []

    class PinnedTransport:
        def __init__(self, **kwargs):
            pass

        def handle_request(self, request):
            calls.append(request)
            return httpx.Response(200)

        def close(self):
            pass

    def resolver(address):
        monkeypatch.setattr(base.socket, 'getaddrinfo', lambda *args, **kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, '', (address, 443))])

    monkeypatch.setattr(base.httpx, 'HTTPTransport', PinnedTransport)
    resolver('127.0.0.1')
    request = httpx.Request('GET', 'https://supplier.example/catalog/')
    transport = base.PublicTransport()
    with pytest.raises(Refused, match='non_public_address'):
        transport.handle_request(request)
    assert not calls
    resolver('93.184.216.34')
    transport.handle_request(request)
    assert calls[0].url.host == '93.184.216.34'
    assert calls[0].headers['host'] == 'supplier.example'
    assert calls[0].extensions['sni_hostname'] == 'supplier.example'


def test_response_limit_and_private_origin_reject_before_parsing():
    calls = []

    def handle(request):
        calls.append(str(request.url))
        return httpx.Response(404 if request.url.path == '/robots.txt' else 200, text='x' * 100)

    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        with pytest.raises(Refused, match='non_public_address'):
            PublicClient(client, 'http://127.0.0.1', 'StockCheck', ['/catalog/'])
        assert not calls
        public = PublicClient(client, 'https://source.test', 'StockCheck', ['/catalog/'], max_bytes=50)
        with pytest.raises(Refused, match='response_too_large'):
            public.get('https://source.test/catalog/large/')

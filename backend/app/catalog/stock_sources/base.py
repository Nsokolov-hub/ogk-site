"""Small, conservative contract shared by public stock adapters."""

import html
import ipaddress
import re
import socket
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import quote, urljoin, urlsplit

import httpx

from app.catalog.normalize import clean_spaces


class Refused(Exception):
    """Access was refused: stop this source, without retries or alternate access."""


class TemporaryUnavailable(Refused):
    """The supplier expressly asked us to wait, or returned a temporary service error."""

    def __init__(self, reason: str, retry_after: float = 0) -> None:
        super().__init__(reason)
        self.retry_after = retry_after


def retry_after_seconds(response: httpx.Response, now: datetime | None = None) -> float:
    raw = response.headers.get('Retry-After', '').strip()
    if raw.isascii() and raw.isdigit():
        # Avoid parsing arbitrarily large integers supplied by a remote server.
        return float(raw) if len(raw) <= 15 else float('inf')
    try:
        target = parsedate_to_datetime(raw)
        if target.tzinfo is None:
            target = target.replace(tzinfo=UTC)
        return max(0, (target - (now or datetime.now(UTC))).total_seconds())
    except (ValueError, TypeError, OverflowError):
        return 0


class ParseChanged(ValueError):
    """The expected warehouse listing cannot be verified; never reconcile it as an empty warehouse."""


@dataclass
class Offer:
    external_id: str
    brand_name: str
    catalog_number: str
    name: str
    url: str
    cas: str | None = None
    pack: str | None = None
    quantity: int | None = None
    price: str | None = None
    # The supplier's declared update date, when present; fetching old news does not renew its stock evidence.
    stock_updated_at: datetime | None = None
    # Some public stock lists identify a substance but omit manufacturer/article. Keep their evidence private.
    review_only: bool = False


@dataclass
class Page:
    offers: list[Offer] = field(default_factory=list)
    # Explicit negative stock evidence invalidates this source's old observations immediately.
    unavailable_ids: list[str] = field(default_factory=list)
    tasks: list[dict[str, Any]] = field(default_factory=list)
    truncated: int = 0
    # An adapter can preserve useful rows while declaring that the full warehouse was not checked.
    incomplete: str | None = None


def text(fragment: str) -> str:
    return clean_spaces(html.unescape(re.sub(r'<[^>]+>', ' ', fragment)))


def check_answer(response: httpx.Response) -> httpx.Response:
    # HTML challenges are sometimes returned as HTTP 403, 429 or 503. Check them before status codes.
    head = response.content[:64000].decode(response.encoding or 'utf-8', errors='replace').lower()
    captcha_form = 'captcha' in head and re.search(
        r'<form[^>]+(?:action|id)\s*=\s*[\"\'][^\"\']*(?:captcha|challenge|verify|/check(?:[/?\"\']|$))', head)
    title_challenge = re.search(r'<title[^>]*>[^<]*(?:captcha|access denied|проверка браузера|проверка безопасности)', head)
    small_widget = len(response.content) < 4000 and 'smartcaptcha' in head and '<form' in head
    explicit_denial = response.status_code in {403, 429, 503} and 'captcha' in head and ('<form' in head or 'captcha' == head.strip())
    if captcha_form or title_challenge or small_widget or explicit_denial or any(marker in head for marker in (
            'cf-chl-', 'challenge-platform', 'проверка браузера', 'antibot-btn',
            'sorry, your request has been denied', '/protect980/', 'подтвердите, что вы не робот', 'verify you are human')):
        raise Refused('captcha')
    if response.status_code in (401, 403, 451):
        raise Refused(str(response.status_code))
    if response.status_code in (408, 429) or 500 <= response.status_code < 600:
        raise TemporaryUnavailable(str(response.status_code), retry_after_seconds(response))
    if 300 <= response.status_code < 400:
        raise Refused('redirect_requires_review')
    response.raise_for_status()
    return response


def _robot_path(value: str) -> str:
    # RFC 9309: compare URI octets; decode only percent-encoded unreserved ASCII, preserving reserved separators.
    def decode(match: re.Match[str]) -> str:
        char = chr(int(match.group(1), 16))
        return char if char.isascii() and (char.isalnum() or char in '-._~') else match.group(0).upper()

    return re.sub(r'%([0-9a-fA-F]{2})', decode,
                  quote(value, safe="/%?*-$&=:+;@!~'(),[]"))


class Robots:
    """Robots allow/disallow groups with longest matching path, wildcard and terminal-dollar support.

    Matching includes the literal query separator. In particular Disallow: /? blocks root queries rather than
    every path, and a longer Allow rule wins over a shorter Disallow. Only these access directives are relevant;
    sitemap, host and crawl-delay never turn a forbidden path into an allowed one.
    """

    def __init__(self, content: str, user_agent: str) -> None:
        groups: list[tuple[list[str], list[tuple[bool, str]]]] = []
        agents: list[str] = []
        rules: list[tuple[bool, str]] = []
        started_rules = False
        for line in content.splitlines():
            name, separator, value = line.split('#', 1)[0].partition(':')
            if not separator:
                continue
            name, value = name.strip().casefold(), value.strip()
            if name == 'user-agent':
                if started_rules:
                    groups.append((agents, rules))
                    agents, rules = [], []
                    started_rules = False
                agents.append(value.casefold())
            elif name in ('allow', 'disallow') and agents:
                started_rules = True
                if value:
                    rules.append((name == 'allow', _robot_path(value)))
        if agents:
            groups.append((agents, rules))
        candidates = [(max((len(a) for a in names if a != '*' and a in user_agent.casefold()), default=0),
                       '*' in names, lines) for names, lines in groups]
        longest = max((length for length, _wildcard, _lines in candidates), default=0)
        self.rules = [rule for length, wildcard, lines in candidates
                      if (length == longest if longest else wildcard) for rule in lines]

    def allowed(self, url: str) -> bool:
        parsed = urlsplit(url)
        target = _robot_path((parsed.path or '/') + (f'?{parsed.query}' if parsed.query else ''))
        matches: list[tuple[int, bool]] = []
        for allow, pattern in self.rules:
            terminal = pattern.endswith('$')
            body = pattern[:-1] if terminal else pattern
            regex = '^' + re.escape(body).replace(r'\*', '.*') + ('$' if terminal else '')
            if re.search(regex, target):
                matches.append((len(body.replace('*', '')), allow))
        return max(matches, default=(0, True))[1]


def _public_host(host: str) -> None:
    """Reject explicit local names and IP addresses before any request, including in mocked clients."""
    if not host or '.' not in host.rstrip('.') or host.rstrip('.').lower().endswith(('.localhost', '.local')):
        # IPv6 literals are additionally rejected below unless globally routable.
        if ':' not in host:
            raise Refused('non_public_address')
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return
    if not address.is_global or address.is_multicast:
        raise Refused('non_public_address')


def public_addresses(host: str, port: int) -> list[str]:
    """Resolve a configured public hostname, requiring every DNS result to be globally routable."""
    _public_host(host)
    try:
        addresses = list(dict.fromkeys(str(result[4][0]) for result in socket.getaddrinfo(
            host, port, type=socket.SOCK_STREAM)))
    except OSError as exc:
        raise TemporaryUnavailable('dns_unavailable') from exc
    if not addresses or any(not ipaddress.ip_address(address).is_global or ipaddress.ip_address(address).is_multicast
                            for address in addresses):
        raise Refused('non_public_address')
    return addresses


class PublicTransport(httpx.BaseTransport):
    """Resolve and pin the destination at the connection boundary; keep TLS SNI and Host intact.

    Each hostname has a separate connection pool to prevent cross-origin reuse on shared IP addresses.
    No system proxy/automatic redirect can change the pinned route.
    """

    def __init__(self) -> None:
        self.transports: dict[str, httpx.HTTPTransport] = {}

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        host = request.url.host
        port = request.url.port or (443 if request.url.scheme == 'https' else 80)
        if request.url.scheme not in {'http', 'https'} or port not in {80, 443} or request.url.userinfo:
            raise Refused('origin_not_allowed')
        addresses = public_addresses(host, port)
        if host not in self.transports:
            self.transports[host] = httpx.HTTPTransport(trust_env=False, limits=httpx.Limits(
                max_connections=2, max_keepalive_connections=2, keepalive_expiry=20))
        # Prefer IPv4 where present, since many hosting environments publish IPv6 without an outbound IPv6 route.
        address = next((value for value in addresses if ':' not in value), addresses[0])
        pinned = httpx.Request(request.method, request.url.copy_with(host=address), headers=request.headers,
                               stream=request.stream, extensions={**request.extensions, 'sni_hostname': host})
        return self.transports[host].handle_request(pinned)

    def close(self) -> None:
        for transport in self.transports.values():
            transport.close()


class PublicClient:
    """Restrict an adapter to its declared origin, public paths and current robots rules.

    Only canonical GET redirects (301/308) inside the declared public paths are followed, with robots checked
    again before every hop. Requests, redirects and robots all share the source's request pacing.
    """

    def __init__(self, client: httpx.Client, origin: str, user_agent: str, paths: list[str], *,
                 pause_seconds: float = 0, pause: Callable[[float], None] = time.sleep,
                 max_bytes: int = 16 * 1024 * 1024) -> None:
        self.client = client
        self.origin = origin.rstrip('/')
        self.user_agent = user_agent
        self.paths = paths
        self.pause_seconds = pause_seconds
        self.pause = pause
        self.max_bytes = max_bytes
        self.last_request: float | None = None
        self.robots: Robots | None = None
        self._check_origin(self.origin)
        request = client.build_request('GET', f'{self.origin}/robots.txt')
        response = self._send(request, 256000)
        if response.status_code != 404:
            check_answer(response)
            if response.status_code != 200 or re.search(r'<(?:!doctype|html)\b', response.text[:1000], re.I):
                raise Refused('robots_unavailable')
            self.robots = Robots(response.text, user_agent)

    def _check_origin(self, url: str) -> None:
        parsed = urlsplit(url)
        if (parsed.scheme not in {'http', 'https'} or f'{parsed.scheme}://{parsed.netloc}' != self.origin or
                parsed.username or parsed.password or parsed.port not in {None, 80, 443}):
            raise Refused('origin_not_allowed')
        _public_host(parsed.hostname or '')

    def _check_url(self, url: str) -> None:
        self._check_origin(url)
        parsed = urlsplit(url)
        # Paths are checked both literally and after percent decoding to reject ambiguous traversal.
        from urllib.parse import unquote

        decoded = unquote(parsed.path)
        normalized = unquote(decoded)
        if '\\' in normalized or '\x00' in normalized or any(part in {'.', '..'} for part in normalized.split('/')):
            raise Refused('path_not_allowed')
        if not any(parsed.path == path or path != '/' and parsed.path.startswith(path.rstrip('/') + '/')
                   for path in self.paths):
            raise Refused('path_not_allowed')
        if self.robots and not self.robots.allowed(url):
            raise Refused('robots_disallow')

    @staticmethod
    def _reject_size(response: httpx.Response) -> None:
        if response.status_code in (401, 403, 451):
            raise Refused(str(response.status_code))
        if response.status_code in (408, 429) or 500 <= response.status_code < 600:
            raise TemporaryUnavailable(str(response.status_code), retry_after_seconds(response))
        raise Refused('response_too_large')

    def _send(self, request: httpx.Request, limit: int) -> httpx.Response:
        if self.last_request is not None:
            delay = self.pause_seconds - (time.monotonic() - self.last_request)
            if delay > 0:
                self.pause(delay)
        self.last_request = time.monotonic()
        # A decompressor can allocate far beyond a compressed chunk before the byte cap is checked.
        request.headers['Accept-Encoding'] = 'identity'
        response = self.client.send(request, follow_redirects=False, stream=True)
        try:
            if response.headers.get('Content-Encoding', 'identity').strip().casefold() not in ('', 'identity'):
                if response.status_code >= 400:
                    self._reject_size(response)
                raise Refused('encoded_response_not_supported')
            # Bound both compressed downloads and decoded data. A too-large body never reaches the parser.
            declared = response.headers.get('Content-Length', '')
            if declared.isascii() and declared.isdigit() and (len(declared) > 10 or int(declared) > limit):
                self._reject_size(response)
            body = bytearray()
            for chunk in response.iter_bytes():
                if time.monotonic() - self.last_request > 40:
                    raise TemporaryUnavailable('response_timeout')
                if len(body) + len(chunk) > limit or response.num_bytes_downloaded > limit:
                    self._reject_size(response)
                body.extend(chunk)
            # Response content is decoded by iter_bytes; do not decode compressed content a second time.
            headers = {key: value for key, value in response.headers.items()
                       if key.lower() not in {'content-encoding', 'content-length'}}
            return httpx.Response(response.status_code, headers=headers, content=bytes(body), request=request)
        finally:
            response.close()

    def _request(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        request = self.client.build_request(method, url, **kwargs)
        visited: set[str] = set()
        for _ in range(5):
            current = str(request.url)
            self._check_url(current)
            if current in visited:
                raise Refused('redirect_loop')
            visited.add(current)
            response = self._send(request, self.max_bytes)
            if method == 'GET' and response.status_code in (301, 308) and response.headers.get('location'):
                if (delay := retry_after_seconds(response)) > 0:
                    raise TemporaryUnavailable('redirect_retry_after', delay)
                target = urljoin(current, response.headers['location'])
                self._check_url(target)  # Validate before making any further network request.
                request = self.client.build_request('GET', target)
                continue
            return check_answer(response)
        raise Refused('redirect_limit')

    def get(self, url: str, **kwargs: Any) -> httpx.Response:
        return self._request('GET', url, **kwargs)

    def post(self, url: str, **kwargs: Any) -> httpx.Response:
        return self._request('POST', url, **kwargs)

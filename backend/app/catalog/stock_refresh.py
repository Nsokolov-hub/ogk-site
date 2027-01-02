"""Frequent stock verification, separate from the long catalogue-discovery crawl.

Chimmed's known manufacturers are rechecked through its public warehouse feed, including explicit delayed
rows. Dia-m's and Labteh's already matched, published offers are revisited directly. The pass never creates products or
reconciles an entire supplier as empty: missing/uncertain rows expire under the short evidence lifetime, while
explicit negative evidence is applied atomically with each page. Its durable queue survives worker restarts.
"""

import json
import logging
import time
from datetime import datetime, timedelta
from typing import Any

import httpx
from sqlalchemy import and_, func, select
from sqlalchemy.orm import Session, sessionmaker

from app.catalog import competitors
from app.catalog import stock_scheduler as scheduler
from app.catalog.models import CompetitorOffer, Packaging, Product
from app.catalog.settings import get_setting, set_setting
from app.catalog.stock_availability import public_products
from app.catalog.stock_sources import dia_m, labteh
from app.catalog.stock_sources.base import Page, ParseChanged, PublicClient, Refused, TemporaryUnavailable
from app.catalog.stock_sources.html import identity
from app.core.db import as_utc, utcnow
from app.core.logs import event

logger = logging.getLogger(__name__)
_DETAIL_SOURCES = {'diam', 'labteh'}
SUPPORTED = {'chimmed', *_DETAIL_SOURCES}
RUN_KEY = 'competitor_refresh_run'
RESULT_KEY = 'competitor_refresh_results'
PENDING_KEY = 'competitor_chimmed_pending'


def configured(db: Session) -> list[str]:
    return [source for source in competitors.stock_sources(db) if source in SUPPORTED]


def due(db: Session, now: datetime | None = None) -> bool:
    """Each source's refresh interval is independent of discovery progress and other sources' cooldowns."""
    return competitors.enabled() and scheduler.can_progress(db, 'refresh', configured(db), now or utcnow())


def start(db: Session, now: datetime, sources: list[str] | None = None) -> dict[str, Any]:
    sources = configured(db) if sources is None else sources
    tasks: list[dict[str, Any]] = []
    if 'chimmed' in sources:
        tasks.append({'s': 'chimmed', 'k': 'refresh-start'})
    if detail_sources := _DETAIL_SOURCES.intersection(sources):
        # Include expired observations too: a current positive page can restore legitimately renewed stock.
        # Only already matched, public products enter this verification lane; discovery owns other products.
        offers = db.scalars(select(CompetitorOffer).join(Packaging, and_(
            Packaging.id == CompetitorOffer.packaging_id, Packaging.product_id == CompetitorOffer.product_id))
            .join(Product, Product.id == CompetitorOffer.product_id).where(
            CompetitorOffer.source.in_(detail_sources), public_products(db))
            .order_by(CompetitorOffer.source, CompetitorOffer.url, CompetitorOffer.external_id))
        urls: dict[tuple[str, str], list[str]] = {}
        for offer in offers:
            urls.setdefault((offer.source, offer.url), []).append(offer.external_id)
        tasks.extend({'s': source, 'url': url, 'page': 1, 'expected_ids': sorted(set(ids))}
                     for (source, url), ids in urls.items())
    return {'startedAt': now.isoformat(), 'queue': tasks,
            'scheduled': {source: [json.dumps(task, sort_keys=True) for task in tasks if task['s'] == source]
                          for source in sources},
            'stats': {source: {'pages': 0, 'offers': 0, 'matched': 0, 'withdrawn': 0, 'errors': 0,
                               'truncated': 0, 'refused': None, 'incomplete': None} for source in sources}}


def fetch(client: PublicClient, task: dict[str, Any], brands: competitors.Brands) -> Page:
    source = task['s']
    if source == 'chimmed' and task.get('k') == 'refresh-start':
        response = client.get(f'{competitors.CHIMMED}/products/storage')
        makers = [name for name in dict.fromkeys(competitors.chimmed_manufacturers(response.text))
                  if brands.find(name) is not None]
        if not makers:
            raise ParseChanged('chimmed: no known manufacturers in directory')
        return Page(tasks=[{'s': 'chimmed', 'k': 'list', 'm': name, 'letter': '', 'page': 1} for name in makers])
    if source in _DETAIL_SOURCES:
        try:
            response = client.get(task['url'])
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code in {404, 410}:
                # A missing page is a broken link, not a statement about the remaining quantity.
                return Page(incomplete=f'detail_http_{exc.response.status_code}')
            raise
        original, canonical = task['url'], str(response.url)
        expected = set(task['expected_ids'])
        # Verify the same article and pack against the original path, including after a 301/308.
        # Never inherit availability from a recommendation or a redirect to a category page.
        result = (labteh.detail(response.text, original, expected) if source == 'labteh'
                  else dia_m.parse(response.text, original))
        verified = []
        withdrawn = set(result.unavailable_ids).intersection(expected)
        for item in result.offers:
            if item.url != original:
                continue
            # Some legacy detail records predate path-based identities.
            if item.external_id not in expected and all(len(key) == 64 for key in expected):
                continue
            if canonical != original:
                if item.external_id not in expected or len(canonical) > 500:
                    continue
                key = identity(canonical, item.catalog_number, item.pack)
                if key != item.external_id:
                    withdrawn.add(item.external_id)
                item.url, item.external_id = canonical, key
            verified.append(item)
        return Page(offers=verified, unavailable_ids=sorted(withdrawn),
                    incomplete=result.incomplete or (None if verified or withdrawn else 'detail_identity_changed'))
    # PublicClient deliberately implements the small get/post contract used by these adapters.
    page = competitors.SOURCES[source](client, task, lambda name: brands.find(name) is not None)  # type: ignore[arg-type]
    return page


def _prioritize_chimmed(db: Session, page: Page, stats: dict[str, Any]) -> None:
    """After a permitted directory read, check unfinished pages first, then start the usual pass.

    Only the non-reconciling refresh lane may use these hints. Check the current maker list again
    and never restore a URL, a response, an access decision or an old stock timestamp.
    """
    pending = get_setting(db, PENDING_KEY)
    if pending:
        set_setting(db, PENDING_KEY, None)
        if utcnow() - as_utc(datetime.fromisoformat(pending['at'])) < timedelta(days=1):
            current = {task['m'] for task in page.tasks}
            resumed = [{'s': 'chimmed', 'k': 'list', 'm': maker, 'letter': letter, 'page': number}
                       for maker, letter, number in pending['pages']
                       if maker in current and 1 <= number <= competitors.CHIMMED_PAGES]
            stats['resumed_pages'] = len(resumed)
            # _enqueue deduplicates initial pages and any pagination rediscovered later.
            page.tasks[:0] = resumed


def turn(sessions: sessionmaker[Session], seconds: float = competitors.TURN_SECONDS) -> dict[str, Any] | None:
    with scheduler.turn_lock(sessions) as acquired:
        return _turn(sessions, seconds) if acquired else None


def _turn(sessions: sessionmaker[Session], seconds: float) -> dict[str, Any] | None:
    with sessions.begin() as db:
        competitors.settle(db, utcnow(), [], utcnow())
        if not due(db):
            return None
        run = competitors.prepare_run(db, 'refresh', configured(db), utcnow(), start)
        set_setting(db, RUN_KEY, run)
        config = get_setting(db, 'competitor_stock') or {}
        source_states = scheduler.state(db)
        batch_limit = max(1, int(config.get('max_pages_per_source') or 120))
        brands = competitors.Brands(db)
    deadline = time.monotonic() + seconds
    first = True
    counts: dict[str, int] = {}
    with competitors.http_client() as client:
        clients: dict[str, PublicClient] = {}
        while run['queue'] and time.monotonic() < deadline:
            task = competitors._next_task(run, counts, batch_limit, source_states)
            if task is None:
                break
            source, stats = task['s'], run['stats'][task['s']]
            if stats['refused']:
                continue
            deferred = None
            pause_seconds = float(scheduler.policies(config, source)['pause_seconds'])
            previous = scheduler.stamp(source_states.get(source, {}).get('last_attempt_at'))
            if not first or previous and (utcnow() - previous).total_seconds() < pause_seconds:
                competitors.pause(pause_seconds)
            first = False
            temporary: TemporaryUnavailable | None = None
            refusal: str | None = None
            try:
                if source not in clients:
                    clients[source] = competitors._public_client(client, source, config)
                page = fetch(clients[source], task, brands)
                if any(next_task.get('s') != source for next_task in page.tasks):
                    raise ParseChanged('cross-source refresh task')
            except TemporaryUnavailable as exc:
                temporary = exc
                event(logger, 'stock_refresh_temporary_error', logging.WARNING, source=source, answer=str(exc))
            except Refused as exc:
                reason = refusal = str(exc)
                if source in clients and reason in ('robots_disallow', 'path_not_allowed', 'redirect_loop',
                                                    'redirect_limit', 'redirect_requires_review', 'origin_not_allowed'):
                    stats['incomplete'] = reason
                    stats['refused'] = reason if not any(t['s'] == source for t in run['queue']) else None
                else:
                    stats['refused'] = reason
                    if source == 'chimmed' and task.get('k') == 'list':
                        # Stop immediately. Revisit these coordinates only on the next scheduled pass
                        # after fresh robots and manufacturer checks. Keep other suppliers moving.
                        pages = [(t['m'], t['letter'], t['page']) for t in [task, *run['queue']]
                                 if t['s'] == source and t.get('k') == 'list']
                        deferred = {'at': utcnow().isoformat(), 'pages': pages}
                        stats['deferred_pages'] = len(pages)
                    run['queue'] = [pending for pending in run['queue'] if pending['s'] != source]
                event(logger, 'stock_refresh_refused', logging.WARNING, source=source, answer=reason)
            except ParseChanged as exc:
                stats['incomplete'] = str(exc)[:200]
                event(logger, 'stock_refresh_parser_changed', logging.WARNING, source=source, error=str(exc)[:200])
            except httpx.RequestError as exc:
                temporary = TemporaryUnavailable(type(exc).__name__)
                event(logger, 'stock_refresh_temporary_error', logging.WARNING, source=source, answer=str(temporary))
            except (httpx.HTTPError, ValueError, KeyError) as exc:
                if task.get('tries', 0) + 1 < competitors.ATTEMPTS:
                    run['queue'].append({**task, 'tries': task.get('tries', 0) + 1})
                else:
                    stats['errors'] += 1
                event(logger, 'stock_refresh_page_failed', logging.WARNING, source=source, error=type(exc).__name__)
            else:
                with sessions.begin() as db:
                    if source == 'chimmed' and task.get('k') == 'refresh-start':
                        _prioritize_chimmed(db, page, stats)
                    if source in _DETAIL_SOURCES:
                        broken = get_setting(db, 'competitor_broken_links') or {}
                        if page.incomplete in {'detail_http_404', 'detail_http_410'}:
                            set_setting(db, 'competitor_broken_links', {**broken, task['url']: utcnow().isoformat()})
                            stats['broken_links'] = stats.get('broken_links', 0) + 1
                        elif task['url'] in broken and (page.offers or page.unavailable_ids):
                            set_setting(db, 'competitor_broken_links',
                                        {url: at for url, at in broken.items() if url != task['url']})
                    withdrawn = db.scalar(select(func.count()).select_from(CompetitorOffer).where(
                        CompetitorOffer.source == source,
                        CompetitorOffer.external_id.in_(set(page.unavailable_ids)))) if page.unavailable_ids else 0
                    kept, hits = competitors.save_page(db, source, page, brands, utcnow(),
                        run_started=datetime.fromisoformat(stats.get('started_at', run['startedAt'])))
                    source_states[source] = scheduler.record_attempt(db, source, success=True)
                    if page.incomplete == 'mass_negative_stock':
                        withdrawn = 0
                    competitors._enqueue(run, source, page.tasks)
                    stats['pages'] += 1
                    stats['offers'] += kept
                    stats['matched'] += hits
                    stats['withdrawn'] += int(withdrawn or 0)
                    stats['truncated'] += page.truncated
                    if page.incomplete:
                        stats['incomplete'] = page.incomplete
                    set_setting(db, RUN_KEY, run)
                continue
            with sessions.begin() as db:
                clients.pop(source, None)
                if temporary:
                    source_states[source] = scheduler.record_attempt(db, source, success=False,
                        reason=str(temporary), temporary=True, retry_after=temporary.retry_after)
                    pages = [(t['m'], t['letter'], t['page']) for t in [task, *run['queue']]
                             if source == 'chimmed' and t['s'] == source and t.get('k') == 'list']
                    competitors._defer(run, task, stats, source_states[source])
                    if pages and stats['errors']:
                        # Retry exhaustion ends this pass. Revisit pending coordinates only after a new
                        # permitted directory check on the next scheduled pass.
                        deferred = {'at': utcnow().isoformat(), 'pages': pages}
                        stats['deferred_pages'] = len(pages)
                else:
                    source_states[source] = scheduler.record_attempt(db, source, success=False, reason=refusal)
                if deferred:
                    set_setting(db, PENDING_KEY, deferred)
                set_setting(db, RUN_KEY, run)
    with sessions.begin() as db:
        result = competitors.finalize_ready(db, run, 'refresh')
    if run['queue']:
        return run
    event(logger, 'stock_refreshed', **{source: stats['matched'] for source, stats in run['stats'].items()})
    return result

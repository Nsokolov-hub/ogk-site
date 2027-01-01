"""Read-only smoke audit of every registered supplier; no database or catalog mutations.

Run from the backend directory: python -m scripts.audit_supplier_sources --output report.json
A sample is deliberately bounded. Robots restrictions, access refusals and challenges end the source audit.
"""

import argparse
import json
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx

from app.catalog import competitors
from app.catalog.assortment_review import target_brand
from app.catalog.settings import DEFAULTS
from app.catalog.stock_sources.base import ParseChanged, PublicClient, PublicTransport, Refused
from app.core.config import settings
from app.core.db import utcnow

MAX_REQUESTS = 5


def audit(source: str, *, check_paused: bool = False) -> dict[str, Any]:
    meta = competitors.META[source]
    result: dict[str, Any] = {
        'source': source, 'name': meta['name'], 'url': meta['url'], 'registry_status': meta['status'],
        'registry_reason': meta.get('reason'), 'responses': [], 'requests': 0, 'sample_pages': 0,
        'observations': 0, 'sample_fields': {}, 'discovered_tasks': 0,
    }
    started = time.monotonic()
    last_request: float | None = None
    configured_paused = source in DEFAULTS['competitor_stock']['paused_sources']
    result['configured_paused'] = configured_paused
    if configured_paused and not check_paused:
        return {**result, 'outcome': 'paused', 'reason': competitors._PAUSE_REASONS.get(source), 'seconds': 0}

    def before_request(request: httpx.Request) -> None:
        nonlocal last_request
        if result['requests'] >= MAX_REQUESTS:
            raise Refused('audit_budget_reached')
        if last_request is not None:
            time.sleep(max(0.0, 2.0 - (time.monotonic() - last_request)))
        last_request = time.monotonic()
        result['requests'] += 1

    def after_response(response: httpx.Response) -> None:
        result['responses'].append({'path': urlsplit(str(response.url)).path, 'status': response.status_code,
                                    'media_type': response.headers.get('content-type', '').split(';')[0],
                                    'retry_after': response.headers.get('retry-after')})

    try:
        with httpx.Client(timeout=httpx.Timeout(15, connect=8), follow_redirects=False, trust_env=False,
                          transport=PublicTransport(),
                          headers={'User-Agent': settings.competitor_user_agent, 'Accept-Language': 'ru'},
                          event_hooks={'request': [before_request], 'response': [after_response]}) as http:
            client = PublicClient(http, str(meta['origin']), settings.competitor_user_agent, list(meta['paths']))
            task = dict(competitors.FIRST[source])
            fields: Counter[str] = Counter()
            for _ in range(1 if configured_paused else 2):
                page = competitors.SOURCES[source](client, task, lambda name: target_brand(name) is not None)  # type: ignore[arg-type]
                result['sample_pages'] += 1
                result['observations'] += len(page.offers)
                result['discovered_tasks'] += len(page.tasks)
                result['explicit_negative'] = result.get('explicit_negative', 0) + len(page.unavailable_ids)
                result['incomplete'] = page.incomplete or result.get('incomplete')
                result['truncated'] = page.truncated or result.get('truncated', 0)
                for offer in page.offers:
                    for field in ('brand_name', 'catalog_number', 'name', 'cas', 'pack', 'quantity', 'price',
                                  'stock_updated_at'):
                        if getattr(offer, field) not in (None, ''):
                            fields[field] += 1
                    if not offer.review_only:
                        fields['identity_candidate'] += 1
                result['sample_fields'] = dict(fields)
                if page.offers or not page.tasks:
                    break
                task = page.tasks[0]
            result['outcome'] = 'observed' if result['observations'] else 'no_confirmed_sample'
    except Refused as exc:
        result.update(outcome='refused', reason=str(exc))
    except ParseChanged as exc:
        result.update(outcome='structure_changed', reason=str(exc))
    except (httpx.HTTPError, OSError, ValueError, KeyError) as exc:
        result.update(outcome='failed', reason=f'{type(exc).__name__}: {exc}'[:200])
    result['seconds'] = round(time.monotonic() - started, 3)
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path)
    parser.add_argument('--source', choices=sorted(competitors.META), action='append')
    parser.add_argument('--check-paused', action='store_true',
                        help='one diagnostic page for paused sources, subject to access and robots rules')
    args = parser.parse_args()
    started = utcnow().isoformat()
    with ThreadPoolExecutor(max_workers=3) as executor:
        results = list(executor.map(partial(audit, check_paused=args.check_paused),
                                    args.source or list(competitors.META)))
    report = {'started_at': started, 'finished_at': utcnow().isoformat(), 'sample_only': True, 'sources': results}
    body = json.dumps(report, ensure_ascii=False, indent=2)
    if args.output:
        args.output.write_text(body + '\n', encoding='utf-8')
    print(body)


if __name__ == '__main__':
    main()

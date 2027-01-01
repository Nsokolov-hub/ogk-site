"""Resumable public assortment crawl for products awaiting catalogue moderation."""

import fcntl
import json
import time
from collections import Counter, deque
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any

import httpx

from app.catalog import competitors
from app.catalog.assortment_review import Candidate
from app.catalog.assortment_sources import algimed, chimmed, dia_m, labteh, laverna, lenreactiv, nevareaktiv, skygen
from app.catalog.stock_sources.base import ParseChanged, PublicClient, Refused, TemporaryUnavailable
from app.core.config import settings
from app.core.db import as_utc, utcnow

BRANDS = tuple(chimmed.MAKERS)
PATHS = {'labteh': labteh.PATHS, 'diam': dia_m.PATHS, 'chimmed': chimmed.PATHS,
         'algimed': algimed.PATHS, 'laverna': laverna.PATHS, 'lenreactiv': lenreactiv.PATHS,
         'nevareaktiv': nevareaktiv.PATHS, 'skygen': skygen.PATHS}
SCOPE = {
    'labteh': 'Выделенные страницы стандартов EDQM и USP и два списка Sigma-Aldrich',
    'diam': 'Открытый каталог реактивов и варианты с явно указанным производителем',
    'chimmed': 'Три каталога производителей, включая позиции под заказ и видимую разбивку по буквам',
    'algimed': 'Доступные складские и акционные публикации с явным производителем и артикулом',
    'laverna': 'Публичный раздел реактивов с явно подписанными позициями',
    'skygen': 'Открытые разделы реактивов и стандартов с явным производителем и артикулом в карточке',
    'csdb': 'В настроенном прайсе отсутствуют производитель и артикул производителя',
    'hplc': 'В проверенных разделах не найден отдельный каталог трёх производителей',
    'vilax': 'Настроены разделы Welch и реактивов, список трёх производителей не подтверждён',
    'nevareaktiv': 'Открытые разделы реактивов и стандартов с явным кодом производителя в номенклатуре',
    'lenreactiv': 'Открытые разделы импортной химии и измерительных приборов с явным обозначением Sigma',
}
PAGE_REFUSALS = {'robots_disallow', 'path_not_allowed', 'redirect_loop', 'redirect_limit',
                 'redirect_requires_review', 'origin_not_allowed'}


@dataclass(frozen=True)
class Task:
    source: str
    url: str
    brand: str = ''
    letter: str = ''
    page: int = 0
    tries: int = 0


def _seeds(source: str, brands: set[str]) -> list[Task]:
    if source == 'labteh':
        return [Task(source, url, brand) for brand in BRANDS if brand in brands for url in labteh.STARTS[brand]]
    if source == 'chimmed':
        return [Task(source, chimmed.catalog_url(brand), brand) for brand in BRANDS if brand in brands]
    if source == 'lenreactiv':
        return [Task(source, url) for url in lenreactiv.STARTS] if 'sigma-aldrich' in brands else []
    urls = {'diam': dia_m.STARTS, 'algimed': algimed.STARTS, 'laverna': (laverna.START,),
            'nevareaktiv': nevareaktiv.STARTS, 'skygen': skygen.STARTS}
    return [Task(source, url) for url in urls.get(source, ())]


def _page(client: PublicClient, task: Task, brands: set[str]) -> tuple[list[Candidate], list[Task], str | None]:
    if task.source == 'chimmed' and task.page:
        records, pages, letters = chimmed.fetch(client, task.brand, task.letter, task.page)
        if task.page > 1:
            return records, [], None
        if pages >= competitors.CHIMMED_PAGES and not task.letter and letters:
            return records, [replace(task, letter=letter, tries=0) for letter in letters], None
        next_pages = [replace(task, page=page, tries=0) for page in range(2, pages + 1)]
        issue = f'catalog_limit:{task.brand}:{task.letter or "all"}' if pages >= competitors.CHIMMED_PAGES else None
        return records, next_pages, issue

    response = client.get(task.url)
    url = str(response.url)
    if task.source == 'chimmed':
        chimmed.verify_catalog(response.text, task.brand)
        return [], [replace(task, page=1, tries=0)], None
    if task.source == 'labteh':
        records, links = labteh.parse(response.text, url, task.brand)
    else:
        parse = {'algimed': algimed.parse, 'diam': dia_m.parse, 'laverna': laverna.parse,
                 'lenreactiv': lenreactiv.parse, 'nevareaktiv': nevareaktiv.parse, 'skygen': skygen.parse}[task.source]
        records, links = parse(response.text, url, brands)
    return records, [replace(task, url=link, tries=0) for link in links], None


def load(path: Path) -> dict[str, Any]:
    state = json.loads(path.read_text(encoding='utf-8'))
    if state.get('format') != 1:
        raise ValueError(f'Неподдерживаемый формат обхода: {path}')
    return state


def _save(path: Path, state: dict[str, Any]) -> None:
    with NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent, delete=False) as file:
        tmp = Path(file.name)
        try:
            json.dump(state, file, ensure_ascii=False, separators=(',', ':'))
            file.close()
            tmp.replace(path)
        finally:
            tmp.unlink(missing_ok=True)


def summary(state: dict[str, Any]) -> dict[str, Any]:
    pending = Counter(task['source'] for task in state['pending'])
    counts = Counter(record['source'] for record in state['records'])
    return {
        'startedAt': state['startedAt'], 'updatedAt': state['updatedAt'], 'brands': state['brands'],
        'pagesRemaining': len(state['pending']), 'observations': len(state['records']),
        'sources': {source: {**report, 'pending': pending[source], 'observations': counts[source],
                             'state': 'paused' if pending[source] else 'partial' if report['issues']
                             else 'finished' if _seeds(source, set(state['brands'])) else 'unsupported'}
                    for source, report in state['reports'].items()},
    }


def _new_state(sources: list[str], brands: list[str]) -> dict[str, Any]:
    seeds = [asdict(task) for source in sources for task in _seeds(source, set(brands))]
    return {'format': 1, 'startedAt': utcnow().isoformat(), 'updatedAt': None, 'sources': sources, 'brands': brands,
            'pending': seeds, 'done': [], 'records': [],
            'reports': {source: {'scope': SCOPE[source], 'pages': 0, 'issues': []} for source in sources}}


def _issue(state: dict[str, Any], task: Task, reason: str, *, retryable: bool = False) -> None:
    issues = state['reports'][task.source]['issues']
    issues.append({'url': task.url, 'brand': task.brand, 'letter': task.letter, 'page': task.page, 'reason': reason,
                   'retryable': retryable})


def _retry_errors(state: dict[str, Any]) -> None:
    retry: set[Task] = set()
    for source, report in state['reports'].items():
        failures = [issue for issue in report['issues'] if issue.get('retryable')]
        if not failures:
            continue
        report['issues'] = [issue for issue in report['issues'] if not issue.get('retryable')]
        report['retriedErrors'] = report.get('retriedErrors', 0) + len(failures)
        retry.update(Task(source, issue['url'], issue['brand'], issue['letter'], issue['page']) for issue in failures)
    state['done'] = [row for row in state['done'] if Task(**row) not in retry]
    state['pending'].extend(asdict(task) for task in sorted(retry, key=lambda task: (task.source, task.url, task.page)))


def _run(path: Path, state: dict[str, Any], delay: float, limit: int | None) -> None:
    order = state['sources']
    if state.get('lastSource') in order:
        split = order.index(state['lastSource']) + 1
        order = order[split:] + order[:split]
    queues = {source: deque(Task(**row) for row in state['pending'] if row['source'] == source) for source in order}
    done = {Task(**row) for row in state['done']}
    scheduled = done | {replace(task, tries=0) for queue in queues.values() for task in queue}
    brands = set(state['brands'])
    clients: dict[str, PublicClient] = {}
    last_request: dict[str, float] = {}
    attempts = 0

    def wait(source: str) -> None:
        now = time.monotonic()
        if (remaining := last_request.get(source, 0) + delay - now) > 0:
            competitors.pause(remaining)
        last_request[source] = time.monotonic()

    def checkpoint(now: datetime) -> None:
        state['pending'] = [asdict(task) for queue in queues.values() for task in queue]
        state['updatedAt'] = now.isoformat()
        _save(path, state)

    def ready(source: str) -> bool:
        retry_at = state['reports'][source].get('retryAt')
        return not retry_at or as_utc(datetime.fromisoformat(retry_at)) <= utcnow()

    with competitors.http_client() as client:
        while any(queue and ready(source) for source, queue in queues.items()) and (limit is None or attempts < limit):
            for source, queue in queues.items():
                if not queue or not ready(source) or (limit is not None and attempts >= limit):
                    continue
                task = queue[0]
                attempts += 1
                state['lastSource'] = source
                wait(source)
                try:
                    if source not in clients:
                        clients[source] = PublicClient(client, str(competitors.META[source]['origin']),
                                                       settings.competitor_user_agent, list(PATHS[source]),
                                                       pause_seconds=delay, pause=competitors.pause)
                        wait(source)
                    records, next_tasks, issue = _page(clients[source], task, brands)
                except TemporaryUnavailable as exc:
                    # Server-requested delays survive CLI invocations. Other sources remain eligible.
                    report = state['reports'][source]
                    now = utcnow()
                    wait_seconds = max(exc.retry_after, 60 * 2 ** min(task.tries, 8))
                    max_seconds = (datetime.max.replace(tzinfo=now.tzinfo) - now).total_seconds() - 1
                    report['retryAt'] = (now + timedelta(seconds=min(wait_seconds, max_seconds))).isoformat()
                    report['temporaryErrors'] = report.get('temporaryErrors', 0) + 1
                    report['lastTemporaryReason'] = str(exc)
                    clients.pop(source, None)
                    if task.tries + 1 < competitors.ATTEMPTS:
                        queue[0] = replace(task, tries=task.tries + 1)
                        checkpoint(utcnow())
                        continue
                    _issue(state, task, str(exc), retryable=True)
                except Refused as exc:
                    _issue(state, task, str(exc))
                    if source not in clients or str(exc) not in PAGE_REFUSALS:
                        # An access denial / challenge stops this source. Siblings at other origins still run.
                        state['reports'][source]['stoppedPages'] = len(queue) - 1
                        queue.clear()
                        checkpoint(utcnow())
                        continue
                except ParseChanged as exc:
                    _issue(state, task, str(exc))
                except (httpx.HTTPError, ValueError) as exc:
                    if task.tries + 1 < competitors.ATTEMPTS:
                        queue.popleft()
                        queue.append(replace(task, tries=task.tries + 1))
                        checkpoint(utcnow())
                        continue
                    temporary = isinstance(exc, httpx.TransportError) or (
                        isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code >= 500)
                    _issue(state, task, str(exc).split('\n', 1)[0][:250], retryable=temporary)
                else:
                    state['reports'][source].pop('retryAt', None)
                    state['reports'][source]['pages'] += 1
                    state['records'].extend(asdict(record) for record in records)
                    if issue:
                        _issue(state, task, issue)
                    for next_task in next_tasks:
                        if next_task not in scheduled:
                            scheduled.add(next_task)
                            queue.append(next_task)
                queue.popleft()
                state['done'].append(asdict(replace(task, tries=0)))
                checkpoint(utcnow())


def crawl(path: Path, sources: list[str], brands: list[str], *, delay: float, limit: int | None = None,
          retry_errors: bool = False) -> dict[str, Any]:
    """Append observations to a private checkpoint file, preserving scheduled URLs between invocations."""
    with path.with_name(path.name + '.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ValueError(f'Обход уже записывает {path}') from exc
        state = load(path) if path.exists() else _new_state(sources, brands)
        if state['sources'] != sources or state['brands'] != brands:
            raise ValueError('Набор источников и брендов должен совпадать с сохранённым запуском')
        if retry_errors:
            _retry_errors(state)
        if retry_errors or not path.exists():
            _save(path, state)
        _run(path, state, max(2.0, delay), limit)
        return summary(state)

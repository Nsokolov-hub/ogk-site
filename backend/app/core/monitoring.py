"""Observability (TZ 12.1): error reports to Sentry or GlitchTip, the health of the parts, a watchdog in the worker.

Error reports carry no personal data: request bodies, cookies and headers other than a few technical ones are
removed before sending. The watchdog alerts the site's Telegram chat about failures nobody would see otherwise.
"""

import logging
import time
from datetime import datetime, timedelta
from typing import Any

import httpx
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.db import as_utc, utcnow
from app.core.logs import event

logger = logging.getLogger('site.monitoring')
SAFE_HEADERS = {'user-agent', 'referer', 'x-request-id', 'content-type', 'accept-language'}


def scrub(report: dict[str, Any], _hint: dict[str, Any]) -> dict[str, Any]:
    request = report.get('request')
    if isinstance(request, dict):
        request.pop('data', None)
        request.pop('cookies', None)
        headers = request.get('headers')
        if isinstance(headers, dict):
            request['headers'] = {k: v for k, v in headers.items() if k.lower() in SAFE_HEADERS}
    report.pop('user', None)
    return report


def init_sentry(component: str) -> bool:
    if not settings.sentry_dsn:
        return False
    import sentry_sdk

    sentry_sdk.init(dsn=settings.sentry_dsn, environment=settings.environment, server_name=component,
                    send_default_pii=False, traces_sample_rate=0.0, before_send=scrub)  # type: ignore[arg-type]
    return True


def check_parts(db: Session) -> dict[str, bool]:
    """Database, search and Redis: what the uptime monitor and the watchdog look at."""
    parts: dict[str, bool] = {}
    try:
        db.execute(text('SELECT 1'))
        parts['database'] = True
    except Exception:
        parts['database'] = False
    try:
        parts['search'] = httpx.get(f'{settings.meili_url.rstrip("/")}/health', timeout=3).status_code == 200
    except httpx.HTTPError:
        parts['search'] = False
    if settings.redis_url:
        from app.core.ratelimit import redis_client

        try:
            parts['redis'] = bool(redis_client().ping())
        except Exception:
            parts['redis'] = False
    return parts


def _stamp(value: Any) -> datetime | None:
    try:
        return as_utc(datetime.fromisoformat(value)) if isinstance(value, str) else None
    except ValueError:
        return None


def supplier_problems(db: Session, now: datetime) -> list[tuple[str, str]]:
    """Use durable per-source state, without sending supplier URLs or raw responses to Telegram."""
    from app.catalog import competitors
    from app.catalog.models import SupplierOfferChange
    from app.catalog.settings import get_setting

    if not competitors.enabled():
        return []
    config = get_setting(db, 'competitor_stock') or {}
    state = get_setting(db, 'competitor_source_state') or {}
    result = get_setting(db, 'competitor_results') or {}
    refresh = get_setting(db, 'competitor_refresh_results') or {}
    found = []
    for source in competitors.stock_sources(db):
        name = competitors.NAMES[source]
        health = state.get(source, {})
        if health.get('manual_required'):
            found.append((f'supplier:{source}:manual', f'{name}: нужна ручная проверка доступа поставщика'))
        elif health.get('failures', 0) >= 3:
            found.append((f'supplier:{source}:failures', f'{name}: повторяющиеся ошибки проверки поставщика'))
        policy = (config.get('source_policies') or {}).get(source, {})
        last = result.get('sources', {}).get(source, {})
        current = refresh.get('sources', {}).get(source, {})
        if last.get('incomplete') or current.get('incomplete'):
            found.append((f'supplier:{source}:incomplete', f'{name}: получена неполная информация, требуется проверка'))
        confirmed = _stamp(health.get('last_success_at'))
        checked = confirmed or _stamp(last.get('checked_at') or result.get('finishedAt'))
        interval = timedelta(days=float(policy.get('every_days') or config.get('every_days') or 1))
        if checked and now - checked > interval * 2:
            found.append((f'supplier:{source}:stale', f'{name}: давно не завершалась проверка поставщика'))
    for key, label in (('competitor_run', 'обход'), ('competitor_refresh_run', 'перепроверка')):
        run = get_setting(db, key) or {}
        queued = len(run.get('queue', []))
        started = _stamp(run.get('startedAt'))
        if queued and started and now - started > timedelta(days=2):
            found.append((f'supplier:{key}:queue', f'{label} поставщиков длится более двух суток, задач: {queued}'))
    pending = db.execute(select(SupplierOfferChange.source, func.count()).where(
        SupplierOfferChange.state == 'pending').group_by(SupplierOfferChange.source)).all()
    for source, count in pending:
        name = competitors.NAMES.get(source, source)
        found.append((f'supplier:{source}:quality', f'{name}: ожидают проверки изменения данных ({count})'))
    return found


class Watchdog:
    """Every few minutes in the worker: search down, the queue stuck, letters failing. One alert per hour each."""

    def __init__(self, every_seconds: float = 300, repeat_after: timedelta = timedelta(hours=1)) -> None:
        self.every = every_seconds
        self.repeat_after = repeat_after
        self.last_run = 0.0
        self.alerted: dict[str, Any] = {}

    def due(self) -> bool:
        return time.monotonic() - self.last_run >= self.every

    def problems(self, db: Session) -> list[tuple[str, str]]:
        from app.outbox.models import OutboxEvent

        found: list[tuple[str, str]] = []
        parts = check_parts(db)
        for name, label in (('search', 'поиск (Meilisearch) не отвечает'), ('redis', 'Redis не отвечает')):
            if parts.get(name) is False:
                found.append((name, label))
        now = utcnow()
        kinds = select(OutboxEvent.kind).where(OutboxEvent.status == 'pending',
                                               OutboxEvent.created_at < now - timedelta(minutes=30))
        if not settings.crm_delivery_enabled:
            kinds = kinds.where(OutboxEvent.kind.not_like('crm.%'))
        stuck = db.scalar(select(func.count()).select_from(kinds.subquery())) or 0
        if stuck:
            found.append(('queue', f'очередь стоит: {stuck} задач ждут дольше 30 минут'))
        failed = db.scalar(select(func.count()).select_from(OutboxEvent).where(
            OutboxEvent.status == 'failed', OutboxEvent.finished_at >= now - timedelta(hours=1),
            OutboxEvent.kind.not_like('crm.%'))) or 0
        if failed:
            found.append(('failed', f'за час не выполнено задач очереди: {failed} (письма, индекс)'))
        found.extend(supplier_problems(db, now))
        return found

    def run(self, db: Session, send: Any) -> list[str]:
        self.last_run = time.monotonic()
        now = utcnow()
        sent: list[str] = []
        for key, label in self.problems(db):
            last = self.alerted.get(key)
            if last is None or now - last >= self.repeat_after:
                self.alerted[key] = now
                event(logger, 'watchdog_alert', logging.WARNING, problem=key)
                send(f'Сайт ({settings.environment}): {label}')
                sent.append(key)
        return sent

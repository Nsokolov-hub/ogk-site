"""Durable, source-specific scheduling shared by discovery and availability verification."""

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta
from threading import Lock
from typing import Any

from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.catalog.settings import get_setting, set_setting
from app.core.db import as_utc, utcnow

STATE_KEY = 'competitor_source_state'
COMMAND_KEY = 'competitor_commands'
HISTORY_KEY = 'competitor_run_history'
RUN_KEYS = {'discovery': 'competitor_run', 'refresh': 'competitor_refresh_run'}
RESULT_KEYS = {'discovery': 'competitor_results', 'refresh': 'competitor_refresh_results'}
MANUAL_REASONS = {'401', '403', '451', 'captcha', 'non_public_address'}
TURN_LOCK = 64129301
COMMAND_LOCK = 64129302
_local_lock = Lock()


def lock_commands(db: Session) -> None:
    """Serialize short command/state updates on PostgreSQL; no lock is held during external HTTP requests."""
    if db.get_bind().dialect.name == 'postgresql':
        db.execute(text('SELECT pg_advisory_xact_lock(:key)'), {'key': COMMAND_LOCK})


@contextmanager
def turn_lock(sessions: sessionmaker[Session]) -> Iterator[bool]:
    """Only one collector turn across both lanes and CLI processes, including across DB commits."""
    bind = sessions.kw.get('bind')
    if isinstance(bind, Engine) and bind.dialect.name == 'postgresql':
        with bind.connect().execution_options(isolation_level='AUTOCOMMIT') as conn:
            acquired = bool(conn.execute(text('SELECT pg_try_advisory_lock(:key)'), {'key': TURN_LOCK}).scalar())
            try:
                yield acquired
            finally:
                if acquired:
                    conn.execute(text('SELECT pg_advisory_unlock(:key)'), {'key': TURN_LOCK})
    else:
        acquired = _local_lock.acquire(blocking=False)
        try:
            yield acquired
        finally:
            if acquired:
                _local_lock.release()


def policies(config: dict[str, Any], source: str) -> dict[str, Any]:
    defaults = {'pause_seconds': config.get('pause_seconds', 2), 'every_days': config.get('every_days', 3),
                'refresh_hours': config.get('refresh_hours', 2), 'priority': 0}
    return {**defaults, **(config.get('source_policies') or {}).get(source, {})}


def stamp(value: Any) -> datetime | None:
    return as_utc(datetime.fromisoformat(value)) if isinstance(value, str) and value else None


def state(db: Session) -> dict[str, dict[str, Any]]:
    return get_setting(db, STATE_KEY) or {}


def blocked(entry: dict[str, Any], now: datetime) -> bool:
    until = stamp(entry.get('retry_at'))
    return bool(entry.get('manual_required') or until and until > now)


def last_completed(result: dict[str, Any], source: str, lane: str) -> datetime | None:
    row = (result.get('sources') or result.get('stats') or {}).get(source)
    if row is not None:
        return stamp(row.get('started_at') if lane == 'refresh' else row.get('checked_at')) or stamp(
            result.get('startedAt') if lane == 'refresh' else result.get('finishedAt'))
    return (stamp(result.get('startedAt') or result.get('finishedAt')) if lane == 'refresh'
            else stamp(result.get('finishedAt'))) if not (result.get('sources') or result.get('stats')) else None


def next_regular(config: dict[str, Any], result: dict[str, Any], source: str, lane: str,
                 now: datetime) -> datetime:
    if lane == 'discovery' and 'finishedAt' in result and result['finishedAt'] is None:
        # Legacy explicit manual run marker remains valid after an upgrade.
        return now
    policy = policies(config, source)
    interval = timedelta(days=float(policy['every_days'] or 3)) if lane == 'discovery' else timedelta(
        hours=float(policy['refresh_hours'] or 2))
    previous = last_completed(result, source, lane)
    return previous + interval if previous else now


def due_sources(db: Session, source_ids: list[str], lane: str, now: datetime) -> list[str]:
    config = get_setting(db, 'competitor_stock') or {}
    result = get_setting(db, RESULT_KEYS[lane]) or {}
    states = state(db)
    return sorted((source for source in source_ids if not blocked(states.get(source, {}), now)
                   and next_regular(config, result, source, lane, now) <= now),
                  key=lambda source: -int(policies(config, source)['priority']))


def commands(db: Session, lane: str) -> dict[str, list[str]]:
    return (get_setting(db, COMMAND_KEY) or {}).get(lane) or {}


def command(db: Session, sources: list[str], lane: str, *, cancel: bool, acknowledge: bool) -> bool:
    lock_commands(db)
    if not sources:
        return False
    all_commands = get_setting(db, COMMAND_KEY) or {}
    current = all_commands.get(lane) or {}
    run = get_setting(db, RUN_KEYS[lane]) or {}
    queued = set(task['s'] for task in run.get('queue', []))
    requested, cancelled = set(current.get('requested', [])), set(current.get('cancelled', []))
    if cancel:
        targets = set(sources).intersection(queued | requested)
        if not targets:
            return False
        cancelled.update(targets)
        requested.difference_update(targets)
    else:
        targets = set(sources)
        states = state(db)
        if acknowledge:
            for source in targets:
                if states.get(source, {}).get('manual_required'):
                    states[source] = {**states[source], 'manual_required': False, 'reason': None,
                                      'failures': 0, 'retry_at': None}
                    queued.discard(source)
            set_setting(db, STATE_KEY, states)
        targets = {source for source in targets if not states.get(source, {}).get('manual_required')}
        targets.difference_update(queued | requested)
        if not targets:
            return False
        requested.update(targets)
        cancelled.difference_update(targets)
    set_setting(db, COMMAND_KEY, {**all_commands, lane: {'requested': sorted(requested),
                                                        'cancelled': sorted(cancelled)}})
    return True


def take_commands(db: Session, lane: str) -> dict[str, list[str]]:
    lock_commands(db)
    all_commands = get_setting(db, COMMAND_KEY) or {}
    current = all_commands.get(lane) or {}
    if current:
        set_setting(db, COMMAND_KEY, {key: value for key, value in all_commands.items() if key != lane})
    return current


def can_progress(db: Session, lane: str, sources: list[str], now: datetime) -> bool:
    run = get_setting(db, RUN_KEYS[lane])
    pending = commands(db, lane)
    states = state(db)
    if pending.get('requested') or pending.get('cancelled'):
        return True
    if not run:
        return bool(due_sources(db, sources, lane, now))
    queue = run['queue']
    allowed = set(sources)
    pending_sources = {task['s'] for task in queue}
    waiting_schedule = any(source not in pending_sources and (source not in run['stats'] or
                          run['stats'][source].get('completed_at')) for source in due_sources(db, sources, lane, now))
    # Empty/disabled/held tasks need a finalizing turn even though no HTTP will happen.
    return waiting_schedule or not queue or any(task['s'] not in allowed or states.get(task['s'], {}).get('manual_required') or
                            not blocked(states.get(task['s'], {}), now) for task in queue)


def apply_stops(run: dict[str, Any], cancelled: list[str], states: dict[str, dict[str, Any]]) -> None:
    sources = set(cancelled)
    for source in run['stats']:
        if run['stats'][source].get('completed_at'):
            continue
        if source in sources:
            run['stats'][source]['incomplete'] = 'cancelled'
        elif states.get(source, {}).get('manual_required'):
            sources.add(source)
            run['stats'][source]['refused'] = states[source].get('reason') or 'manual_required'
    run['queue'] = [task for task in run['queue'] if task['s'] not in sources]


def record_attempt(db: Session, source: str, *, success: bool, reason: str | None = None,
                   retry_after: float = 0, temporary: bool = False, now: datetime | None = None) -> dict[str, Any]:
    lock_commands(db)
    now = now or utcnow()
    states = state(db)
    entry = dict(states.get(source, {}))
    entry['last_attempt_at'] = now.isoformat()
    if success:
        entry.update(last_success_at=now.isoformat(), failures=0, retry_at=None, reason=None, manual_required=False)
    elif reason in MANUAL_REASONS:
        entry.update(manual_required=True, retry_at=None, reason=reason,
                     manual_events=int(entry.get('manual_events', 0)) + 1)
    elif temporary:
        failures = int(entry.get('failures', 0)) + 1
        # A supplier's explicit Retry-After always wins over the capped exponential local delay.
        delay = max(60 * 2 ** min(failures - 1, 8), retry_after)
        max_seconds = (datetime.max.replace(tzinfo=now.tzinfo) - now).total_seconds() - 1
        deadline = now + timedelta(seconds=min(delay, max_seconds))
        entry.update(failures=failures, reason=reason, retry_at=deadline.isoformat(),
                     temporary_errors=int(entry.get('temporary_errors', 0)) + 1)
    elif reason:
        entry['reason'] = reason
    states[source] = entry
    set_setting(db, STATE_KEY, states)
    return entry


def history(db: Session) -> list[dict[str, Any]]:
    return get_setting(db, HISTORY_KEY) or []


def record_history(db: Session, lane: str, run: dict[str, Any], result: dict[str, Any]) -> None:
    now = result['finishedAt']
    new = [{'source': source, 'lane': lane, 'started_at': run['stats'][source].get('started_at', run['startedAt']),
            'checked_at': now, **result['sources'][source]} for source in run['stats']]
    set_setting(db, HISTORY_KEY, (new + history(db))[:100])

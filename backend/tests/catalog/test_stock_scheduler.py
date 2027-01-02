"""Per-source cooldowns, commands and run history survive restarts without stopping other suppliers."""

from datetime import timedelta
from typing import Any

import httpx

from app.catalog import competitors, stock_refresh
from app.catalog import stock_scheduler as scheduler
from app.catalog.settings import get_setting, set_setting
from app.catalog.stock_sources.base import Offer, Page
from app.core.config import settings
from app.core.db import utcnow


def configure(sessions, monkeypatch, sources: list[str], policies: dict[str, Any] | None = None):
    monkeypatch.setattr(settings, 'competitor_stock_enabled', True)
    monkeypatch.setattr(competitors, 'pause', lambda _: None)
    with sessions.begin() as db:
        set_setting(db, 'competitor_stock', {**get_setting(db, 'competitor_stock'), 'sources': sources,
                                            'paused_sources': [], 'source_policies': policies or {}})


def adapter(client, task, wanted):
    source = task['s']
    url = str(competitors.META[source]['url'])
    client.get(url)
    return Page(offers=[Offer('external', 'Maker', f'SKU-{source}', 'Reagent', url)])


def test_retry_after_is_shared_and_other_source_finishes_while_queue_waits(sessions, monkeypatch):
    configure(sessions, monkeypatch, ['chimmed', 'skygen'])
    calls: list[str] = []
    limiting = True

    def handle(request):
        calls.append(request.url.host)
        if request.url.path == '/robots.txt':
            return httpx.Response(404)
        if request.url.host == 'chimmed-new.ru' and limiting:
            return httpx.Response(429, headers={'Retry-After': '3600'})
        return httpx.Response(200)

    monkeypatch.setattr(competitors, 'http_client', lambda: httpx.Client(transport=httpx.MockTransport(handle)))
    for source in ('chimmed', 'skygen'):
        monkeypatch.setitem(competitors.SOURCES, source, adapter)
    before = utcnow()
    run = competitors.turn(sessions, seconds=1000)
    assert run and [task['s'] for task in run['queue']] == ['chimmed']
    assert run['queue'][0]['tries'] == 1
    assert calls.count('chimmed-new.ru') == 2  # robots plus one permitted request; no immediate retry
    with sessions.begin() as db:
        outcome = get_setting(db, 'competitor_results')['sources']['skygen']
        assert outcome['complete'] and outcome['pages'] == 1
        source_state = competitors.source_schedule_state(db)['chimmed']
        assert source_state['reason'] == '429' and source_state['failures'] == 1 and not source_state.get('manual_required')
        retry_at = scheduler.stamp(source_state['retry_at'])
        assert retry_at is not None and retry_at >= before + timedelta(hours=1)
        assert source_state['next_refresh_at'] == source_state['retry_at']
        assert not stock_refresh.due(db)  # refresh respects discovery cooldown, even without its own prior run
        assert not competitors.due(db)
        assert competitors.run_history(db)[0]['source'] == 'skygen'
    assert competitors.turn(sessions, seconds=1000) is None
    assert calls.count('chimmed-new.ru') == 2
    limiting = False
    with sessions.begin() as db:
        states = scheduler.state(db)
        states['chimmed']['retry_at'] = (utcnow() - timedelta(seconds=1)).isoformat()
        set_setting(db, scheduler.STATE_KEY, states)
    result = competitors.turn(sessions, seconds=1000)
    assert result and result['sources']['chimmed']['complete'] and result['sources']['skygen']['complete']
    assert result['sources']['chimmed']['pages'] == 1
    assert result['sources']['chimmed']['temporary_errors'] == 1
    with sessions() as db:
        assert scheduler.state(db)['chimmed']['retry_at'] is None
        assert [x['source'] for x in competitors.run_history(db)] == ['chimmed', 'skygen']


def test_manual_captcha_hold_does_not_trigger_global_check_or_refresh(sessions, monkeypatch):
    configure(sessions, monkeypatch, ['chimmed', 'skygen'])
    calls = []
    monkeypatch.setitem(competitors.SOURCES, 'skygen', adapter)

    def handle(request):
        calls.append(request.url.host)
        if request.url.host == 'chimmed-new.ru':
            return httpx.Response(403, text='<form><div class="smartcaptcha"></div></form>')
        return httpx.Response(404 if request.url.path == '/robots.txt' else 200)

    monkeypatch.setattr(competitors, 'http_client', lambda: httpx.Client(transport=httpx.MockTransport(handle)))
    result = competitors.run_all(sessions)
    assert result and result['sources']['chimmed']['refused'] == 'captcha'
    with sessions.begin() as db:
        assert not stock_refresh.due(db)
        assert scheduler.state(db)['chimmed']['manual_required']
        assert competitors.request_run(db)
    competitors.run_all(sessions)
    assert calls.count('chimmed-new.ru') == 1
    with sessions.begin() as db:
        assert competitors.request_run(db, 'chimmed')
        assert not scheduler.state(db)['chimmed']['manual_required']
        assert competitors.cancel_run(db, 'chimmed')
    competitors.run_all(sessions)
    assert calls.count('chimmed-new.ru') == 1


def test_individual_intervals_and_priority_are_applied(sessions, monkeypatch):
    configure(sessions, monkeypatch, ['chimmed', 'skygen', 'diam'], {
        'skygen': {'every_days': .25, 'priority': 10},
        'chimmed': {'every_days': 4, 'refresh_hours': 12},
        'diam': {'every_days': .25, 'refresh_hours': .5}})
    now = utcnow()
    old = (now - timedelta(days=1)).isoformat()
    with sessions.begin() as db:
        for key in ('competitor_results', 'competitor_refresh_results'):
            set_setting(db, key, {'startedAt': old, 'finishedAt': old})
        assert scheduler.due_sources(db, competitors.stock_sources(db), 'discovery', now) == ['skygen', 'diam']
        nexts = competitors.source_schedule_state(db)
        next_at = scheduler.stamp(nexts['chimmed']['next_discovery_at'])
        assert next_at is not None and next_at > now + timedelta(days=2)
        assert competitors.request_run(db, 'chimmed')
        run = competitors.prepare_run(db, 'discovery', competitors.stock_sources(db), now, competitors.start)
        assert [task['s'] for task in run['queue']] == ['chimmed']
        set_setting(db, 'competitor_run', run)
        assert competitors.cancel_run(db, 'chimmed')
        cancelled = competitors.prepare_run(db, 'discovery', competitors.stock_sources(db), now, competitors.start)
        assert all(task['s'] != 'chimmed' for task in cancelled['queue'])
        assert cancelled['stats']['chimmed']['incomplete'] == 'cancelled'


def test_exclusive_turn_lock_blocks_concurrent_cli_and_worker(sessions):
    with scheduler.turn_lock(sessions) as first:
        with scheduler.turn_lock(sessions) as second:
            assert first and not second
    with scheduler.turn_lock(sessions) as released:
        assert released

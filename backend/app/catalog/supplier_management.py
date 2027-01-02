"""Administrative supplier controls shared by the site and the signed CRM channel."""

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.catalog import competitors, stock_refresh, stock_scheduler
from app.catalog.settings import DEFAULTS, get_setting, set_setting
from app.core.db import utcnow
from app.core.errors import DomainError


class SourcePolicy(BaseModel):
    model_config = ConfigDict(extra='forbid')
    pause_seconds: float | None = Field(default=None, ge=2, le=60, strict=True, allow_inf_nan=False)
    every_days: float | None = Field(default=None, ge=0.25, le=30, strict=True, allow_inf_nan=False)
    refresh_hours: float | None = Field(default=None, ge=0.5, le=24, strict=True, allow_inf_nan=False)
    priority: int | None = Field(default=None, ge=0, le=10, strict=True)


class QualityPolicy(BaseModel):
    model_config = ConfigDict(extra='forbid')
    quality_min_rows: int = Field(ge=2, le=10_000, strict=True)
    quality_loss_ratio: float = Field(ge=0.05, le=1, strict=True, allow_inf_nan=False)
    quality_price_ratio: float = Field(ge=0.05, le=10, strict=True, allow_inf_nan=False)
    quality_quantity_ratio: float = Field(default=10, ge=2, le=1000, strict=True, allow_inf_nan=False)


class SupplierCommand(BaseModel):
    model_config = ConfigDict(extra='forbid')
    action: Literal['configure', 'run', 'cancel', 'quality', 'review']
    source: str | None = Field(default=None, max_length=30)
    lane: Literal['discovery', 'refresh'] = 'discovery'
    enabled: bool | None = None
    feed_enabled: bool | None = None
    policy: SourcePolicy | None = None
    quality: QualityPolicy | None = None
    issue_id: str | None = Field(default=None, min_length=1, max_length=36)
    approve: bool | None = None

    @model_validator(mode='after')
    def requirements(self) -> 'SupplierCommand':
        if self.action == 'configure' and (not self.source or self.enabled is None and self.policy is None and self.feed_enabled is None):
            raise ValueError('Укажите поставщика и настройки')
        if self.action == 'quality' and self.quality is None:
            raise ValueError('Укажите пороги проверки')
        if self.action == 'review' and (not self.issue_id or self.approve is None):
            raise ValueError('Укажите изменение и решение')
        return self


def known_source(source: str | None) -> None:
    if source is not None and source not in competitors.META:
        raise DomainError('SUPPLIER_UNKNOWN', 'Неизвестный поставщик', 422, 'source')


def settings_view(config: dict[str, Any]) -> dict[str, Any]:
    """Explicit public administrative fields; no credentials or arbitrary adapter options."""
    defaults = DEFAULTS['competitor_stock']
    keys = ('sources', 'every_days', 'pause_seconds', 'refresh_hours', 'max_pages_per_source', 'keep_days',
            'fresh_hours', 'source_policies', 'quality_min_rows', 'quality_loss_ratio', 'quality_price_ratio', 'quality_quantity_ratio', 'authorized_feed_sources')
    fallback: dict[str, Any] = {'source_policies': {}, 'quality_min_rows': 10, 'quality_loss_ratio': 0.35,
                               'quality_price_ratio': 0.5, 'quality_quantity_ratio': 10, 'authorized_feed_sources': []}
    return {**{key: config.get(key, defaults.get(key, fallback.get(key))) for key in keys},
            'paused_sources': competitors.paused_sources(config)}


def snapshot(db: Session, source: str | None = None) -> dict[str, Any]:
    from app.catalog.models import SupplierOfferChange
    from app.catalog.stock_quality import change_view

    known_source(source)
    state = competitors.status(db)
    config = get_setting(db, 'competitor_stock') or {}
    changes = select(SupplierOfferChange)
    if source:
        changes = changes.where(SupplierOfferChange.source == source)
    ordered = changes.order_by(SupplierOfferChange.observed_at.desc(), SupplierOfferChange.id.desc())
    history = db.scalars(ordered.limit(50))
    issues = db.scalars(ordered.where(SupplierOfferChange.state == 'pending').limit(50))
    return {**state, 'settings': settings_view(config), 'refreshSources': sorted(stock_refresh.SUPPORTED),
            'configurableSources': [code for code, meta in competitors.META.items()
                                    if meta['status'] in ('supported', 'review_only')],
            'sourceState': competitors.source_schedule_state(db), 'runHistory': competitors.run_history(db),
            'commands': {lane: stock_scheduler.commands(db, lane) for lane in stock_scheduler.RUN_KEYS},
            'changes': [preview_change(change_view(row)) for row in history],
            'issues': [preview_change(change_view(row)) for row in issues]}


def preview_change(item: dict[str, Any]) -> dict[str, Any]:
    details = dict(item.get('details') or {})
    if row_ids := details.pop('row_ids', None):
        details['row_count'] = len(row_ids)
        details['sample_row_ids'] = row_ids[:20]
    return {**item, 'details': details}


def command(db: Session, body: SupplierCommand, actor: str) -> dict[str, Any]:
    known_source(body.source)
    if body.action in ('configure', 'quality'):
        # Concurrent settings editors merge source-specific options with the current configuration.
        competitors.lock_commands(db)
        config = dict(get_setting(db, 'competitor_stock') or {})
        if body.action == 'quality':
            assert body.quality is not None
            config.update(body.quality.model_dump())
        else:
            assert body.source is not None
            source = body.source
            if (body.enabled is not None or body.policy is not None) and \
                    competitors.META[source]['status'] not in ('supported', 'review_only'):
                raise DomainError('SUPPLIER_UNSUPPORTED', 'Для этого источника нужен подтверждённый способ проверки',
                                  422, 'source')
            if body.enabled is not None:
                sources, paused = list(config.get('sources') or ()), competitors.paused_sources(config)
                if body.enabled and source not in sources:
                    sources.append(source)
                config['sources'] = sources if body.enabled else [entry for entry in sources if entry != source]
                config['paused_sources'] = [entry for entry in paused if entry != source]
            if body.feed_enabled is not None:
                feed_sources = list(config.get('authorized_feed_sources') or ())
                if body.feed_enabled and source not in feed_sources:
                    feed_sources.append(source)
                config['authorized_feed_sources'] = (feed_sources if body.feed_enabled else
                                                    [entry for entry in feed_sources if entry != source])
            if body.policy is not None:
                policies = dict(config.get('source_policies') or {})
                values = body.policy.model_dump(exclude_unset=True)
                values = {**(policies.get(source) or {}), **values}
                policies[source] = {key: value for key, value in values.items() if value is not None}
                config['source_policies'] = policies
        set_setting(db, 'competitor_stock', config)
        return {'changed': True}
    if body.action == 'review':
        from app.catalog.stock_quality import resolve_issue

        assert body.issue_id is not None and body.approve is not None
        try:
            resolved = resolve_issue(db, body.issue_id, body.approve, actor, utcnow())
        except ValueError as exc:
            raise DomainError('SUPPLIER_REVIEW_INVALID', str(exc)[:200], 409) from None
        return {'changed': True, 'review': preview_change(resolved)}
    if body.source and body.lane == 'refresh' and body.source not in stock_refresh.SUPPORTED:
        raise DomainError('SUPPLIER_UNSUPPORTED', 'Перепроверка отдельных остатков для этого источника недоступна',
                          422, 'source')
    if body.action == 'run':
        if not competitors.enabled():
            raise DomainError('SUPPLIER_PARSER_DISABLED', 'Сборщик источников выключен на сервере', 409)
        if body.source and body.source not in competitors.stock_sources(db):
            raise DomainError('SUPPLIER_PARSER_DISABLED', 'Сначала включите источник', 409)
        changed = competitors.request_run(db, body.source, body.lane)
    else:
        changed = competitors.cancel_run(db, body.source, body.lane)
    return {'changed': changed}

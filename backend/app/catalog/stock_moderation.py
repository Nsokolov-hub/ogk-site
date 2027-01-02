"""Bounded creation of review cards from explicit, current supplier observations.

This path reuses the same identity checks as the CRM import and the existing assortment moderation transaction.
A manager still approves the link to CRM and the sales catalog. Existing products and packs are left intact.
"""

import argparse
import json
from typing import Any

from sqlalchemy.orm import Session, sessionmaker

from app.catalog import assortment_review, competitors
from app.catalog.models import CompetitorOffer
from app.catalog.settings import get_setting, set_setting
from app.core.config import settings
from app.core.db import SessionLocal
from app.crm.stock_exchange import Exchange, lock

BATCH_LIMIT = 100
CURSOR_KEY = 'competitor_moderation_cursor'


def stage(db: Session, *, apply: bool = False, limit: int = BATCH_LIMIT,
          after: str | None = None, source: str | None = None) -> dict[str, Any]:
    if not 1 <= limit <= 500:
        raise ValueError('limit must be between 1 and 500')
    if source and source not in competitors.META:
        raise ValueError('unknown supplier')
    if apply:
        lock(db)
    query = competitors.fresh_offers(db).where(CompetitorOffer.identity_confirmed.is_(True),
                                                CompetitorOffer.product_id.is_(None))
    if source:
        query = query.where(CompetitorOffer.source == source)
    if after:
        query = query.where(CompetitorOffer.id > after)
    rows = list(db.scalars(query.order_by(CompetitorOffer.id).limit(limit + 1)))
    has_more = len(rows) > limit
    rows = rows[:limit]
    exchange = Exchange(db)
    candidates = []
    rejected = []
    for offer in rows:
        identity = exchange.offer(offer)
        if identity.get('reason') or identity.get('product_id'):
            rejected.append({'offer_id': offer.id, 'reason': identity.get('reason') or 'existing_product'})
            continue
        candidates.append(assortment_review.Candidate(offer.source, offer.url, offer.brand_name,
                                                        offer.catalog_number, offer.name, offer.pack, offer.cas))
    report = assortment_review.ingest(db, candidates, apply=apply, all_registered=True)
    return {**report, 'scanned': len(rows), 'rejected': rejected, 'has_more': has_more,
            'next_cursor': rows[-1].id if has_more else None}


def stage_if_enabled(sessions: sessionmaker[Session]) -> dict[str, Any] | None:
    if not settings.competitor_auto_moderation_enabled or not competitors.enabled():
        return None
    with sessions.begin() as db:
        lock(db)
        report = stage(db, apply=True, after=get_setting(db, CURSOR_KEY))
        set_setting(db, CURSOR_KEY, report['next_cursor'])
        return report


def main() -> None:
    parser = argparse.ArgumentParser(description='Проверить создание карточек на модерации по предложениям поставщиков')
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--limit', type=int, default=BATCH_LIMIT)
    parser.add_argument('--after')
    parser.add_argument('--source', choices=sorted(competitors.META))
    args = parser.parse_args()
    with SessionLocal.begin() as db:
        result = stage(db, apply=args.apply, limit=args.limit, source=args.source, after=args.after)
    print(json.dumps(result, ensure_ascii=False, default=str))


if __name__ == '__main__':
    import app.models  # noqa: F401

    main()

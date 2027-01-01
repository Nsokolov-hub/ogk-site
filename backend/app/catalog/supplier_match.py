"""Bounded similarity suggestions for an employee reviewing an unresolved observation.

The score ranks evidence; it never becomes a binding identity or a stock confirmation. Candidates require a
known manufacturer and the exact CAS, even when the supplier's SKU and display name differ.
"""

from difflib import SequenceMatcher
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.catalog import competitors
from app.catalog.identity import public_packagings
from app.catalog.models import CompetitorOffer, Packaging, Product
from app.catalog.normalize import cas_or_none, clean_spaces, compact


def similarity(first: str | None, second: str | None) -> float:
    left, right = clean_spaces(first).casefold(), clean_spaces(second).casefold()
    return SequenceMatcher(None, left, right, autojunk=False).ratio() if left and right else 0.0


def suggest(db: Session, offer: CompetitorOffer) -> list[dict[str, Any]]:
    maker = competitors.Brands(db).find(offer.brand_name)
    cas = cas_or_none(offer.cas)
    if not maker or not cas:
        return []
    candidates = list(db.scalars(select(Product).where(Product.brand_id == maker, Product.cas == cas,
        Product.status.in_(['published', 'draft', 'moderation']), Product.controlled.is_(None),
        Product.discontinued.is_(False)).order_by(Product.id).limit(51)))
    if not candidates or len(candidates) > 50:
        return []  # A very broad substance group has insufficient identity evidence for a useful shortlist.
    packs = list(db.scalars(select(Packaging).where(Packaging.product_id.in_([item.id for item in candidates]))))
    supplier_size = competitors._pack_size(offer.pack)
    result: list[dict[str, Any]] = []
    for product in candidates:
        allowed = public_packagings(product, [pack for pack in packs if pack.product_id == product.id])
        pack_matches = [pack for pack in allowed if supplier_size and
                        supplier_size == (competitors._pack_size(pack.label_en) or competitors._pack_size(pack.label_ru))]
        numbers = [product.catalog_number, *[pack.catalog_number for pack in allowed]]
        article_score = max(similarity(compact(offer.catalog_number), compact(number)) for number in numbers)
        name_score = max(similarity(offer.name, product.name_en), similarity(offer.name, product.name_ru))
        score = round(0.55 + 0.25 * article_score + 0.15 * name_score + 0.05 * bool(pack_matches), 2)
        if score < 0.65:
            continue
        result.append({'product_id': product.id, 'article': product.catalog_number,
                       'name': product.name_ru or product.name_en, 'cas': cas, 'score': score,
                       'pack_match': len(pack_matches) == 1,
                       'packaging': [pack.label_ru for pack in pack_matches][:3],
                       'requires_review': True})
    return sorted(result, key=lambda row: (-row['score'], row['product_id']))[:5]

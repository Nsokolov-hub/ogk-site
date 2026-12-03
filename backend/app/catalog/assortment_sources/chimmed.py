"""The public Химмед brand catalogue uses the same read-only POST as its pagination widget."""

import re
from urllib.parse import urlencode

from app.catalog.assortment_review import Candidate
from app.catalog.competitors import CHIMMED, CHIMMED_PAGES
from app.catalog.normalize import clean_spaces, parse_pack
from app.catalog.stock_sources.base import ParseChanged, PublicClient
from app.catalog.stock_sources.html import Document

MAKERS = {'edqm': 'EDQM', 'usp': 'USP', 'sigma-aldrich': 'Sigma-Aldrich'}
CATALOG = f'{CHIMMED}/manufactors/catalog'
LOAD = f'{CHIMMED}/products/load'
PATHS = ('/manufactors/catalog', '/products/load')


def catalog_url(brand: str) -> str:
    return f'{CATALOG}?{urlencode({"name": MAKERS[brand]})}'


def verify_catalog(content: str, brand: str) -> None:
    root = Document(content).root
    if not any(node.attrs.get('name') == 'manufactor' and node.text() == MAKERS[brand] for node in root.find('h1')):
        raise ParseChanged('chimmed: manufacturer landing page missing')


def fetch(client: PublicClient, brand: str, letter: str, page: int) -> tuple[list[Candidate], int, list[str]]:
    maker = MAKERS[brand]
    response = client.post(LOAD, json={
        'type': 'manufactor', 'filterStorage': False, 'filterPromo': False, 'filterManufactor': maker,
        'filterSubType': False, 'subType': None, 'letter': letter or None, 'otherType': None,
        'pagination': {'currentPage': page, 'perPage': page},
    }, headers={'Accept': 'application/json', 'X-Requested-With': 'XMLHttpRequest', 'Referer': catalog_url(brand)})
    data = response.json()
    if not isinstance(data, dict):
        raise ParseChanged('chimmed: catalogue response missing')
    total, current = data.get('totalPages'), data.get('currentPage')
    if type(total) is not int or not 0 <= total <= CHIMMED_PAGES or current != page:
        raise ParseChanged('chimmed: unexpected catalogue pagination')
    raw = data.get('products')
    rows = raw.get('list') if isinstance(raw, dict) else raw
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows) or (total and not rows):
        raise ParseChanged('chimmed: catalogue rows missing')
    filters = data.get('filters')
    letters = filters.get('firstLettersProducts') if isinstance(filters, dict) else None
    if not isinstance(letters, list) or any(not isinstance(value, str) or not re.fullmatch(r'[\w]', value)
                                            for value in letters):
        raise ParseChanged('chimmed: catalogue letters missing')
    out = []
    for row in rows:
        if row.get('manufactorName') != maker:
            raise ParseChanged('chimmed: manufacturer filter did not hold')
        if not {'name', 'art_number', 'id', 'url'} <= row.keys():
            raise ParseChanged('chimmed: catalogue identity columns changed')
        number, name = clean_spaces(str(row['art_number'] or '')), clean_spaces(str(row['name'] or ''))
        if not number or not name:
            continue
        slug, identifier = str(row['url'] or ''), str(row['id'] or '')
        link = (f'{CHIMMED}/products/{slug}-id={identifier}' if re.fullmatch(r'[A-Za-z0-9_-]+', slug)
                and identifier.isdigit() else catalog_url(brand))
        pack = clean_spaces(str(row.get('packing') or ''))
        parsed_pack = parse_pack(pack)
        value = row.get('cas')
        out.append(Candidate('chimmed', link, maker, number, name,
                             pack if parsed_pack and parsed_pack.unit else None, value if isinstance(value, str) else None))
    return out, total, list(dict.fromkeys(letters))

"""Вилакс: quantities in a single product card, never generic warehouse prose.

The spreadsheet's old chromatography category is empty; its visible Welch navigation leads to the active
column catalogue and its reagent navigation to bottle packs. Public cards explicitly distinguish
«Есть в наличии: 3» from «Нет в наличии».
"""

import re
from collections.abc import Callable
from typing import Any
from urllib.parse import urlsplit

import httpx

from app.catalog.normalize import parse_pack
from app.catalog.stock_sources.base import Offer, Page, ParseChanged, check_answer
from app.catalog.stock_sources.html import Document, Node, identity, links, public_url, tasks

ORIGIN = 'https://vilax.ru'
START = f'{ORIGIN}/catalog/oborudovanie_i_materialy/kolonki_khromatograficheskie/'
PREFIXES = ('/catalog/oborudovanie_i_materialy/welch/',
            '/catalog/oborudovanie_i_materialy/kolonki_khromatograficheskie/',
            '/catalog/khimicheskie_reaktivy/')
_TITLE = re.compile(r'^(\S+(?:\s+Chemika)?)\s+([A-Za-z0-9][A-Za-z0-9._-]*)\s+(.+)$', re.I)
_STOCK = re.compile(r'Есть\s+в\s+наличии\s*:\s*(\d+)', re.I)
_UNAVAILABLE = re.compile(r'Нет\s+в\s+наличии', re.I)
_ALPHA_CATEGORY = '/catalog/khimicheskie_reaktivy/alpha_chemika/'


def product_title(anchor: Node):
    match = _TITLE.match(anchor.text())
    return match if match and any(char.isdigit() for char in match[2]) else None


def parse(page: str, url: str) -> Page:
    root = Document(page).root
    out = Page()
    products = [(anchor, match) for anchor in root.find('a') if (match := product_title(anchor))]
    seen: set[str] = set()
    for anchor, match in products:
        product_url = public_url(anchor.attrs.get('href', ''), url, PREFIXES)
        if not product_url or product_url in seen:
            continue
        seen.add(product_url)
        scope = anchor.parent
        stock_scope = None
        for _ in range(7):
            if scope is None:
                break
            local_urls = {public_url(candidate.attrs.get('href', ''), url, PREFIXES)
                          for candidate in scope.find('a')} - {None}
            if len(local_urls) > 1:
                break
            if _STOCK.search(scope.text()) or _UNAVAILABLE.search(scope.text()):
                stock_scope = scope
            scope = scope.parent
        # Availability sits in the top sub-block, while price and sale unit are sibling elements. Keep the
        # largest scope containing this one identity, stopping before any neighbouring product card.
        scope = stock_scope
        label = scope.text() if scope else ''
        marker = _STOCK.search(label)
        missing = _UNAVAILABLE.search(label)
        external_id = identity(product_url, match[2])
        if marker and missing:
            out.incomplete = 'card_stock_marker_conflict'
            continue
        if not marker:
            if missing:
                out.unavailable_ids.append(external_id)
            else:
                out.incomplete = 'card_stock_marker_missing'
            continue
        quantity = int(marker[1])
        if quantity <= 0:
            out.unavailable_ids.append(external_id)
            continue
        # Read after the availability count, so «3» units cannot become the first digit of the price.
        price = re.search(r'[\d][\d\s\xa0.,]*\s*(?:₽|руб\.)', label[marker.end():])
        # Reagent titles expose the actual bottle size. «/шт» is only the sale unit and must not replace 100 г.
        packs = [value for value in re.findall(r'\(([^()]*)\)', anchor.text())
                 if (parsed := parse_pack(value)) and parsed.unit]
        pack = packs[-1] if packs else ('1 шт' if re.search(r'/\s*шт\b', label) else None)
        brand = match[1]
        if brand.casefold() == 'alpha' and urlsplit(product_url).path.startswith(_ALPHA_CATEGORY):
            brand = 'Alpha Chemika'
        out.offers.append(Offer(external_id, brand, match[2], anchor.text(), product_url,
                                pack=pack, quantity=quantity, price=price.group().strip() if price else None))
    # Listing cards provide complete identity and quantity. Follow categories/pagination, not every detail page.
    discovered = [link for link in links(root, url, PREFIXES)
                  if not re.search(r'/\d+/$', urlsplit(link).path)]
    discovered.sort(key=lambda link: '?' not in link)
    out.tasks, out.truncated = tasks(discovered, 'vilax')
    if not products:
        if 'Не нашли товары в разделе' in root.text() and discovered:
            out.incomplete = 'requested_category_empty_using_public_navigation'
        else:
            raise ParseChanged('vilax_product_cards_missing')
    return out


def page(client: httpx.Client, task: dict[str, Any], wanted: Callable[[str], bool]) -> Page:
    response = check_answer(client.get(task['url']))
    return parse(response.text, str(response.url))

"""Лабтех: explicit stock only in the catalogue table's «Срок поставки» cell.

Observed rows have a manufacturer article and CAS in the linked title, a separate internal SKU and mostly
8–12 week delivery estimates. A price or an order button never indicates stock.
"""

import re
from collections.abc import Callable
from typing import Any
from urllib.parse import urlsplit

import httpx

from app.catalog.normalize import cas_or_none
from app.catalog.stock_sources.base import Offer, Page, ParseChanged, check_answer
from app.catalog.stock_sources.html import (
    Document,
    header_table,
    identity,
    links,
    negative,
    positive,
    public_url,
    tasks,
)

ORIGIN = 'https://labteh.com'
START = f'{ORIGIN}/catalog/khimicheskie-reaktivy/'
PREFIXES = ('/catalog/khimicheskie-reaktivy/', '/catalog/standarty/')
_BRAND = (r'Sigma\s*[-–—]\s*Aldrich|Sigma Aldrich|Sigma|Supelco|Pharmaffiliates|Pharmafiliates|'
          r'Scharlau|Alpha Chemika|CDH|СDH|Macklin|Aladdin|BIDEpharm|BLDpharm|Tekkim|Dr\.? Ehrenstorfer')
_IDENTITY = re.compile(rf'\b(?P<brand>{_BRAND})(?:\s*,\s*|\s+|(?<=Aldrich)(?=[0-9]))'
                       r'(?P<number>[A-Za-z0-9][A-Za-z0-9._-]*)\s*(?:,|\(|$)', re.I)
_STANDARD = re.compile(r'^Стандарт\s+(?:(?P<usp>USP)\s+(?P<usp_number>\d{7})|'
                       r'(?:EP|ЕР|EDQM)\s+(?P<edqm_number>[A-Z]\d{7}))\s+(?P<title>.+)$', re.I)
_PACK = re.compile(r'(?:\d+\s*[xх×]\s*)?\d+(?:[.,]\d+)?\s*(?:мкг|мг|кг|г|мкл|мл|л|шт\.?|mg|kg|g|ml|l)\b', re.I)
_DEALER_SKU = re.compile(r',\s*(\d-\d{5})\s*$')


def title_identity(title: str) -> tuple[str, str, str | None, str | None] | None:
    # Manufacturer identity precedes CAS; the final «2-xxxxx» is Лабтех's own SKU.
    head = re.split(r'\bCAS\b', _DEALER_SKU.sub('', title), maxsplit=1, flags=re.I)[0]
    cas_match = re.search(r'\bCAS\s*:?\s*(\d{2,7}-\d{2}-\d)\b', title, re.I)
    cas = cas_or_none(cas_match[1]) if cas_match else None
    if standard := _STANDARD.match(head):
        brand = 'USP' if standard['usp'] else 'EDQM'
        packs = _PACK.findall(standard['title'])
        return brand, standard['usp_number'] or standard['edqm_number'], cas, packs[0] if packs else None
    matches = list(_IDENTITY.finditer(head))
    if not matches:
        return None
    match = matches[-1]
    if not any(char.isdigit() for char in match['number']):
        return None
    packs = list(_PACK.finditer(head[:match.start()]))
    return match['brand'], match['number'], cas, packs[-1].group() if packs else None


def parse(page: str, url: str) -> Page:
    root = Document(page).root
    out = Page()
    found = False
    product_urls: set[str] = set()
    for headings, table_rows in header_table(root, ('наименование', 'срок поставки')):
        found = True
        item = next(i for i, value in enumerate(headings) if 'наименование' in value)
        shipping = next(i for i, value in enumerate(headings) if 'срок поставки' in value)
        price = next((i for i, value in enumerate(headings) if 'цена' in value), None)
        for row in table_rows:
            if len(row) <= max(item, shipping):
                out.incomplete = 'catalogue_table_changed'
                continue
            anchors = row[item].find('a')
            if not anchors:
                out.incomplete = 'missing_product_link'
                continue
            title = anchors[0].text()
            href = re.sub(r'\?sphrase_id=\d+$', '', anchors[0].attrs.get('href', ''))
            product_url = public_url(href, url, PREFIXES)
            if not product_url or product_url == url or urlsplit(product_url).query:
                out.incomplete = 'product_link_changed'
                continue
            product_urls.add(product_url)
            available, quantity = positive(row[shipping].text())
            if not available:
                if negative(row[shipping].text()) or quantity == 0:
                    if details := title_identity(title):
                        out.unavailable_ids.append(identity(product_url, details[1], details[3]))
                else:
                    out.incomplete = 'delivery_marker_changed'
                continue
            found_identity = title_identity(title)
            if not found_identity:
                out.incomplete = 'manufacturer_identity_missing'
                # The row still explicitly confirms stock. Preserve it for manager review rather than hiding
                # the supplier merely because its manufacturer spelling is not in our title grammar.
                case = re.search(r'\bCAS\s*:?\s*(\d{2,7}-\d{2}-\d)', title, re.I)
                packs = list(_PACK.finditer(re.split(r'\bCAS\b', title, maxsplit=1, flags=re.I)[0]))
                pack = packs[-1].group() if packs else None
                out.offers.append(Offer(identity(product_url, '', pack), '', '', title, product_url,
                                        cas=cas_or_none(case[1]) if case else None, pack=pack, quantity=quantity,
                                        price=row[price].text() if price is not None and len(row) > price else None,
                                        review_only=True))
                continue
            brand, number, cas, pack = found_identity
            out.offers.append(Offer(identity(product_url, number, pack), brand, number, title, product_url,
                                    cas=cas, pack=pack, quantity=quantity,
                                    price=row[price].text() if price is not None and len(row) > price else None))
    # These two parent listings already contain all rows in their manufacturer subcategories. Crawling both
    # every parent page and every brand/category page repeatedly spends the budget on duplicate products.
    current_path = urlsplit(url).path
    discovered = [link for link in links(root, url, PREFIXES)
                  if link.split('?')[0] not in product_urls and
                  (urlsplit(link).path == current_path or urlsplit(link).path in PREFIXES)]
    discovered.sort(key=lambda link: urlsplit(link).path != current_path)
    out.tasks, out.truncated = tasks(discovered, 'labteh')
    if not found:
        raise ParseChanged('labteh_delivery_table_missing')
    return out


def page(client: httpx.Client, task: dict[str, Any], wanted: Callable[[str], bool]) -> Page:
    response = check_answer(client.get(task['url']))
    return parse(response.text, str(response.url))


def detail(content: str, url: str, expected_ids: set[str]) -> Page:
    """Recheck the specific pack by linking the product heading to its one dealer-SKU row."""
    root = Document(content).root
    headings = root.find('h1')
    if len(headings) != 1:
        raise ParseChanged('labteh_detail_heading_missing')
    title = headings[0].text()
    dealer = _DEALER_SKU.search(title)
    manufacturer = title_identity(title)
    if not dealer or not manufacturer:
        raise ParseChanged('labteh_detail_identity_missing')
    brand, article, cas, pack = manufacturer
    key = identity(url, article, pack)
    if key not in expected_ids:
        raise ParseChanged('labteh_detail_identity_changed')
    matches: list[tuple[str, str | None]] = []
    for headers, table_rows in header_table(root, ('каталожный номер', 'срок поставки')):
        item = next(i for i, value in enumerate(headers) if 'каталожный номер' in value)
        shipping = next(i for i, value in enumerate(headers) if 'срок поставки' in value)
        price = next((i for i, value in enumerate(headers) if 'цена' in value), None)
        matches.extend((row[shipping].text(), row[price].text() if price is not None else None)
                       for row in table_rows if len(row) == len(headers) and row[item].text() == dealer[1])
    if len(matches) != 1:
        raise ParseChanged('labteh_detail_stock_row_missing')
    label, price_label = matches[0]
    available, quantity = positive(label)
    if available:
        return Page(offers=[Offer(key, brand, article, title, url, cas=cas, pack=pack, quantity=quantity,
                                  price=price_label)])
    if quantity == 0 or negative(label):
        return Page(unavailable_ids=[key])
    return Page(incomplete='labteh_detail_stock_unconfirmed')

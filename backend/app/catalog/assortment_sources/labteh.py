"""Лабтех assortment from dedicated standard and Sigma-Aldrich catalogue lists."""

import re
from urllib.parse import urljoin, urlsplit

from app.catalog.assortment_review import Candidate
from app.catalog.normalize import cas_or_none
from app.catalog.stock_sources.base import ParseChanged
from app.catalog.stock_sources.html import Document, Node, header_table
from app.catalog.stock_sources.labteh import ORIGIN

_PRODUCT_PATHS = {
    'edqm': '/catalog/standarty/ep-standarty-farmakopeynye/',
    'usp': '/catalog/standarty/usp-standarty-farmakopeynye/',
    'sigma-aldrich': '/catalog/khimicheskie-reaktivy/khimreaktivy-sigma-aldrich/',
}
_SIGMA_BRAND_PATH = '/brands/sigma-aldrich/'
_SUPELCO_PRODUCT_PATH = '/catalog/khimicheskie-reaktivy/supelco-khimicheskie-reaktivy/'
STARTS: dict[str, tuple[str, ...]] = {brand: (ORIGIN + path,) for brand, path in _PRODUCT_PATHS.items()}
STARTS['sigma-aldrich'] += (ORIGIN + _SIGMA_BRAND_PATH,)
PATHS = (*_PRODUCT_PATHS.values(), _SIGMA_BRAND_PATH)

# EP/USP in a reagent description often denotes its grade. Only a printed standards identity
# in the matching standards section establishes the manufacturer. The Sigma page likewise
# includes product text with grade designations before its actual manufacturer and article.
_STANDARD = {
    'edqm': re.compile(r'^Стандарт\s+(?:EP|ЕР|EDQM)\s+([A-Z]\d{7}(?:-[A-Z0-9]+)?)\s+(.+)$', re.I),
    'usp': re.compile(r'^Стандарт\s+USP\s+(\d{7}(?:-[A-Z0-9]+)?)\s+(.+)$', re.I),
}
_SIGMA = re.compile(r'^(.+?)[\s,]+(?:Sigma(?:\s*[-–—]\s*Aldrich|\s+Aldrich)(?:\s+|(?=[0-9]))|Sigma\s+)'
                    r'([A-Z0-9][A-Z0-9._+/\-]*)\s*$', re.I)
_INTERNAL_ARTICLE = re.compile(r',\s*\d-\d{5}\s*$')
_CAS_FIELD = re.compile(r',\s*CAS\b\s*:?\s*', re.I)
_CAS_NUMBER = re.compile(r'(?<!\d)0*(\d{2,7}-\d{2}-)0?(\d)(?!\d)')
_PACK = (r'(?:\d+\s*[xх×*]\s*)?\d+(?:[.,]\d+)?\s*'
         r'(?:мкг|мг|кг|г|мкл|мл|л|mg|kg|g|µg|ug|ul|ml|l|фл\.?|амп\.?|шт\.?|vials?|ampoules?|pcs|IU|МЕ|ЕД)')
_STANDARD_PACK = re.compile(rf'\(({_PACK})\)', re.I)
_SIGMA_PACK = re.compile(rf'(?<!\w)({_PACK})(?!\w)', re.I)
_PAGER = re.compile(r'PAGEN_1=([1-9][0-9]*)')


def _article_and_name(title: str, brand: str) -> tuple[str, str, str | None, str | None] | None:
    title = _INTERNAL_ARTICLE.sub('', title)
    fields = _CAS_FIELD.split(title, maxsplit=1)
    head = fields[0]
    cas_field = fields[1] if len(fields) == 2 else ''
    cas_numbers = {value for prefix, digit in _CAS_NUMBER.findall(cas_field)
                   if (value := cas_or_none(prefix + digit))}
    cas = next(iter(cas_numbers)) if len(cas_numbers) == 1 else None
    if brand in _STANDARD:
        identity = _STANDARD[brand].fullmatch(head)
        if not identity:
            return None
        article, name = identity.groups()
        packs = _STANDARD_PACK.findall(name)
        pack = packs[0] if packs else None
    else:
        identity = _SIGMA.fullmatch(head)
        if not identity:
            return None
        name, article = identity.groups()
        if not any(char.isdigit() for char in article):
            return None
        packs = _SIGMA_PACK.findall(name)
        pack = packs[-1] if packs else None
    # The source supplies a compound name and often meaningful grade, concentration or impurity
    # qualifiers; leave those as written and read the measured sale unit into its own field.
    return article, name.strip(' ,;'), pack, cas


def _page_links(root: Node, url: str) -> list[str]:
    page_url = urlsplit(url)
    current = _PAGER.fullmatch(page_url.query)
    page_number = int(current[1]) if current else 1
    pages: dict[int, str] = {}
    for anchor in root.find('a'):
        target = urlsplit(urljoin(url, anchor.attrs.get('href', '')))
        match = _PAGER.fullmatch(target.query)
        if match and not target.fragment and (target.scheme, target.netloc, target.path) == (
                page_url.scheme, page_url.netloc, page_url.path):
            pages[int(match[1])] = target.geturl()
    if page_number + 1 in pages:
        return [pages[page_number + 1]]
    if any(number > page_number for number in pages):
        raise ParseChanged('labteh: catalogue pager skipped the next page')
    return []


def parse(content: str, url: str, brand: str) -> tuple[list[Candidate], list[str]]:
    product_path = _PRODUCT_PATHS[brand]
    listing_url = urlsplit(url)
    if listing_url._replace(query='', fragment='').geturl() not in STARTS[brand] or (
            listing_url.query and not _PAGER.fullmatch(listing_url.query)):
        raise ParseChanged('labteh: unexpected catalogue section')
    # The source puts a Sigma item in the Supelco category. Manufacturer text still has
    # to identify it explicitly, and the cross-listed detail page is never enqueued.
    product_paths = (product_path, _SUPELCO_PRODUCT_PATH) if listing_url.path == _SIGMA_BRAND_PATH else (product_path,)
    root = Document(content).root
    candidates = []
    for headers, table_rows in header_table(root, ('наименование', 'срок поставки')):
        item = next(i for i, heading in enumerate(headers) if 'наименование' in heading)
        for row in table_rows:
            if len(row) <= item:
                continue
            for anchor in row[item].find('a'):
                target = urlsplit(urljoin(url, anchor.attrs.get('href', '')))
                if (target.scheme, target.netloc) != (listing_url.scheme, listing_url.netloc) or target.query:
                    continue
                if not any(target.path.startswith(path) and re.fullmatch(r'[^/]+/', target.path.removeprefix(path))
                           for path in product_paths):
                    continue
                if identity := _article_and_name(anchor.text(), brand):
                    article, name, pack, cas = identity
                    candidates.append(Candidate(source='labteh', url=target._replace(fragment='').geturl(),
                                                brand=brand, article=article, name=name, pack=pack, cas=cas))
                    break
    if not candidates:
        raise ParseChanged('labteh: catalogue table or manufacturer identities missing')
    return candidates, _page_links(root, url)

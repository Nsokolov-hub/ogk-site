"""ЛенРеактив lists some Sigma-Aldrich manufacturer articles in its item titles."""

import re
from urllib.parse import urljoin, urlsplit

from app.catalog.assortment_review import Candidate
from app.catalog.stock_sources.base import ParseChanged
from app.catalog.stock_sources.html import Document

ORIGIN = 'https://lenreactiv.ru'
_SECTIONS = {
    '/shop/himicheskaya/importnaya_himiya/': 'импортная химия',
    '/shop/oborudovanie/izmeritelnye_pribory/': 'оборудование измерительное',
}
PATHS = tuple(_SECTIONS)
STARTS = tuple(ORIGIN + path for path in PATHS)
_BRAND = 'sigma-aldrich'
_SIGMA = r'Sigma\s*[-–—]\s*Aldrich'
_ARTICLE = r'[A-Z0-9][A-Z0-9._+/\-]*'
_IDENTITIES = (
    re.compile(rf'(?P<name>.+?)\s+{_SIGMA}\s+(?:№\s*)?(?P<article>{_ARTICLE})', re.I),
    re.compile(rf'(?P<name>.+?)\s*(?:№|арт\.\s+)(?P<article>{_ARTICLE})\s+{_SIGMA}', re.I),
)
_PACK = re.compile(r'(?<!\w)(\d+(?:[.,]\d+)?\s*(?:мкг|мг|кг|г|мкл|мл|л|шт))(?!\w)', re.I)
_PAGE = re.compile(r'p=(?:0|[1-9][0-9]*)')


def parse(content: str, url: str, brands: set[str]) -> tuple[list[Candidate], list[str]]:
    if _BRAND not in brands:
        return [], []
    current = urlsplit(url)
    if current._replace(query='', fragment='').geturl() not in STARTS or (
            current.query and not _PAGE.fullmatch(current.query)):
        raise ParseChanged('lenreactiv: unexpected catalogue section')
    root = Document(content).root
    heading = _SECTIONS[current.path]
    if not any(node.text().casefold() == heading for tag in ('h1', 'h2') for node in root.find(tag)):
        raise ParseChanged('lenreactiv: catalogue heading missing')
    candidates = []
    pages: dict[str, None] = {}
    found_item = False
    for anchor in root.find('a'):
        target = urlsplit(urljoin(url, anchor.attrs.get('href', '')))
        if (target.scheme, target.netloc) != (current.scheme, current.netloc) or target.fragment:
            continue
        if target.path == current.path and _PAGE.fullmatch(target.query):
            page_url = target._replace(query='').geturl() if target.query == 'p=0' else target.geturl()
            if page_url != url:
                pages[page_url] = None
            continue
        # A numeric ID in the dealer URL proves that this anchor leads to a product, not
        # that the ID is the manufacturer article. Only record a printed manufacturer/SKU pair.
        if not target.path.startswith(current.path) or target.query or not re.fullmatch(
                r'[0-9]+/', target.path.removeprefix(current.path)):
            continue
        found_item = True
        title = anchor.text()
        identity = next((match for pattern in _IDENTITIES if (match := pattern.fullmatch(title))), None)
        if not identity or not any(char.isdigit() for char in identity['article']):
            continue
        name = identity['name'].strip(' ,;')
        packs = _PACK.findall(name)
        candidates.append(Candidate('lenreactiv', target.geturl(), _BRAND, identity['article'], name,
                                    packs[-1].casefold() if packs else None))
    if not found_item:
        raise ParseChanged('lenreactiv: catalogue product links missing')
    return candidates, list(pages)

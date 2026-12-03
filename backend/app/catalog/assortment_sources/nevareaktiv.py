"""НеваРеактив lists manufacturer codes separately from its own order identifiers."""

import re
from urllib.parse import urljoin, urlsplit

from app.catalog.assortment_review import Candidate, target_brand
from app.catalog.normalize import cas_or_none, parse_pack, split_pack_suffix
from app.catalog.stock_sources.base import ParseChanged
from app.catalog.stock_sources.html import Document, Node

ORIGIN = 'https://www.nevareaktiv.ru'
PATHS = ('/catalog',)
STARTS = (f'{ORIGIN}/catalog/himicheskie-reaktivy-osobo-chistye-himicheskie-veschestva-i-tehnicheskaya-himiya',
          f'{ORIGIN}/catalog/analiticheskie-standarty')
_LIST = re.compile(r'/catalog/[a-z0-9-]+/items')
_DETAIL = re.compile(r'/catalog/[a-z0-9-]+/items/[a-z0-9-]+')
_PAGE = re.compile(r'page=[1-9][0-9]*')
_SKU = r'[A-Z0-9][A-Z0-9._+/-]*'
_BRAND_CODE = re.compile(rf'(?P<brand>SIGMA[- ]ALDRICH|ALDRICH|SIGMA|EDQM|USP)[-:\s]+(?P<sku>{_SKU})', re.I)
_CODES = {'sigma-aldrich': re.compile(_SKU, re.I), 'edqm': re.compile(r'[A-Z]\d{7}(?:-[A-Z0-9]+)?', re.I),
          'usp': re.compile(r'\d{7}(?:-[A-Z0-9]+)?', re.I)}


def _named(scope: Node, name: str) -> list[Node]:
    return [node for node in scope.walk() if name in node.attrs.get('class', '').split()]


def _identity(code: str, manufacturer: str = '') -> tuple[str, str] | None:
    match = _BRAND_CODE.fullmatch(code)
    declared = target_brand(manufacturer)
    if match:
        token, sku = match['brand'], match['sku']
        brand = 'sigma-aldrich' if token.casefold() == 'aldrich' else target_brand(token)
        if manufacturer and declared != brand:
            return None
    elif declared:
        brand, sku = declared, code
    else:
        return None
    if brand and _CODES[brand].fullmatch(sku) and any(char.isdigit() for char in sku):
        return brand, sku
    return None


def _same_origin(scope: Node, url: str) -> list[tuple[str, str, str]]:
    out = []
    for anchor in scope.find('a'):
        target = urlsplit(urljoin(url, anchor.attrs.get('href', '')))
        if f'{target.scheme}://{target.netloc}' == ORIGIN and not target.fragment:
            out.append((target.path, target.query, target.geturl()))
    return out


def _listing(root: Node, url: str, brands: set[str]) -> list[str]:
    sections = _named(root, 'subcategory-good-list')
    if len(sections) != 1:
        raise ParseChanged('neva_catalogue_listing_missing')
    listing_url = urlsplit(url).path
    pages = [link for node in _named(sections[0], 'pagination') for path, query, link in _same_origin(node, url)
             if path == listing_url and _PAGE.fullmatch(query) and link != url]
    rows = _named(sections[0], 'string')
    if not rows:
        raise ParseChanged('neva_catalogue_listing_rows_missing')
    matches: list[str] = []
    for row in rows:
        names = _named(row, 'name')
        if len(names) != 1:
            continue
        identities = {identity for node in names[0].find('p') if (identity := _identity(node.text())) is not None}
        if any(brand in brands for brand, _sku in identities):
            matches.extend(link for path, query, link in _same_origin(names[0], url)
                           if not query and path.startswith(listing_url + '/') and _DETAIL.fullmatch(path))
    return list(dict.fromkeys([*matches, *pages]))


def _detail(root: Node, url: str, brands: set[str]) -> list[Candidate]:
    scopes = [node for node in _named(root, 'item-characteristics') if node.attrs.get('id') == 'item_characteristics']
    names = [node.text() for node in root.find('h1') if node.attrs.get('itemprop') == 'name']
    if len(scopes) != 1 or len(names) != 1:
        raise ParseChanged('neva_catalogue_product_missing')
    fields: dict[str, set[str]] = {}
    for prop in _named(scopes[0], 'item-property'):
        labels, values = _named(prop, 'text'), _named(prop, 'value')
        if len(labels) == len(values) == 1 and values[0].text():
            fields.setdefault(labels[0].text().casefold(), set()).add(values[0].text())
    manufacturer = fields.get('производитель', set())
    if len(manufacturer) > 1:
        raise ParseChanged('neva_catalogue_manufacturer_conflict')
    declared = next(iter(manufacturer), '')
    codes = fields.get('код производителя', set())
    # An unprefixed general document number is never an article, even with a known manufacturer.
    standards = {code for label, values in fields.items() if label.startswith('нтд')
                 for code in values if _BRAND_CODE.fullmatch(code)}
    identities = {identity for code in codes | standards if (identity := _identity(code, declared)) is not None}
    if len(identities) > 1:
        raise ParseChanged('neva_catalogue_article_conflict')
    if not identities:
        return []
    brand, article = next(iter(identities))
    if brand not in brands:
        return []
    _, pack = split_pack_suffix(article, None)
    sale_sizes = fields.get('фасовка', set())
    if pack is None and len(sale_sizes) == 1:
        size = parse_pack(next(iter(sale_sizes)))
        # A shop may list one bottle as «1 шт» even when its manufacturer size is unknown.
        if size and size.unit in {'ug', 'mg', 'g', 'kg', 'ul', 'ml', 'l', 'ampoule', 'vial'}:
            pack = size
    cases = {cas for value in fields.get('cas', set()) if (cas := cas_or_none(value))}
    return [Candidate('nevareaktiv', url, brand, article, names[0], pack.label_en if pack else None,
                      next(iter(cases)) if len(cases) == 1 else None)]


def parse(content: str, url: str, brands: set[str]) -> tuple[list[Candidate], list[str]]:
    root = Document(content).root
    path = urlsplit(url).path
    if url in STARTS:
        lists = [link for scope in _named(root, 'main-catalog') for path, query, link in _same_origin(scope, url)
                 if _LIST.fullmatch(path) and not query]
        if not lists:
            raise ParseChanged('neva_catalogue_sections_missing')
        return [], list(dict.fromkeys(lists))
    if _LIST.fullmatch(path):
        return [], _listing(root, url, brands)
    if _DETAIL.fullmatch(path):
        return _detail(root, url, brands), []
    raise ParseChanged('neva_catalogue_path_changed')

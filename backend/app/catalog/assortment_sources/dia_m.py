"""Диаэм's public catalogue: manufacturer identity and variants independently of warehouse status."""

import re
from urllib.parse import parse_qs, urlsplit

from app.catalog.assortment_review import Candidate, target_brand
from app.catalog.normalize import cas_or_none, clean_spaces, parse_pack
from app.catalog.stock_sources.base import ParseChanged
from app.catalog.stock_sources.dia_m import PREFIXES as PATHS
from app.catalog.stock_sources.dia_m import START
from app.catalog.stock_sources.html import Document, Node, header_table, links, public_url, rows

STARTS = (START, START + 'vremenno-nedostupnye-reaktivy/')
_UMBRELLA = 'Merck (Millipore, Sigma-Aldrich, Supelco)'
_LISTING = re.compile(r'^/catalog/reactive/(?:letter-\d+|vremenno-nedostupnye-reaktivy)/$')
_STANDARDS = '/catalog/reactive/standartnye-obraztsy-gso-co/'
_CAS = re.compile(r'\b\d{2,7}-\d{2}-\d\b')
_CAS_LABEL = re.compile(r'CAS(?:[- .]?(?:no\.?|номер))?\s*:?', re.I)


def _named(scope: Node, name: str) -> list[Node]:
    return [node for node in scope.walk() if name in node.attrs.get('class', '').split()]


def _text(scope: Node, name: str) -> str:
    nodes = _named(scope, name)
    return nodes[0].text() if len(nodes) == 1 else ''


def _cas(values: list[str], descriptions: list[Node]) -> str | None:
    values = [*values, *(row[1].text() for scope in descriptions for table in scope.find('table')
                         for row in rows(table) if len(row) == 2 and _CAS_LABEL.fullmatch(row[0].text()))]
    cases = {found for value in values for raw in _CAS.findall(value) if (found := cas_or_none(raw))}
    return next(iter(cases)) if len(cases) == 1 else None


def _article(value: str) -> bool:
    # Manufacturer articles have digits. In particular "N" and category titles are quote form placeholders.
    return bool(re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9 ._+/()\-]{0,149}', value) and re.search(r'[0-9]', value))


def _photographed_brand(card: Node, models: list[Node]) -> str | None:
    # In the supplier's own gallery caption an explicit brand precedes the common Merck vendor footer.
    # The footer itself and ordinary mention of Sigma in a site's title/descriptions prove nothing.
    if {clean_spaces(model.attrs.get('data-manufacturer')) for model in models} != {_UMBRELLA}:
        return None
    fields = [part.strip().casefold() for gallery in _named(card, 'product-card__swiper')
              for image in gallery.find('a')
              if (caption := image.attrs.get('data-fancybox-title', '')).endswith(', ' + _UMBRELLA)
              for part in caption.removesuffix(', ' + _UMBRELLA).split(',')[1:]]
    if 'sigma-aldrich' in fields and not {'merck', 'supelco', 'millipore', 'fluka'}.intersection(fields):
        return 'sigma-aldrich'
    return None


def _card_rows(listing: Node, url: str, brands: set[str]) -> tuple[list[Candidate], list[str]]:
    candidates: list[Candidate] = []
    details: list[str] = []
    for card in _named(listing, 'product-card'):
        models = _named(card, 'product-model')
        anchors = _named(card, 'product-card__name')
        references = _named(card, 'product-card__link')
        if not models:
            for anchor in references or anchors:
                if (detail := public_url(anchor.attrs.get('href', ''), url, PATHS)) and not urlsplit(detail).query:
                    details.append(detail)
            continue
        if len(anchors) != 1:
            continue
        detail = public_url(anchors[0].attrs.get('href', ''), url, PATHS)
        name = anchors[0].text().strip(' ,')
        if not detail or urlsplit(detail).query or not name:
            continue
        photographed = _photographed_brand(card, models)
        cas = _cas([name, *(node.text() for node in _named(card, 'cas_link'))], _named(card, 'product-card__text'))
        for model in models:
            brand = target_brand(clean_spaces(model.attrs.get('data-manufacturer'))) or photographed
            if brand is None or brand not in brands:
                continue
            article = _text(model, 'product-model__article')
            internal_value = clean_spaces(model.attrs.get('data-value'))
            if not _article(article) or internal_value and internal_value != article:
                details.append(detail)
                continue
            pack = _text(model, 'product-model__amount')
            candidates.append(Candidate('diam', detail, brand, article, name, pack or None, cas))
    return candidates, details


def _detail_rows(detail: Node, url: str, brands: set[str]) -> list[Candidate]:
    headings = detail.find('h1')
    if len(headings) != 1:
        raise ParseChanged('diam_catalogue_detail_heading_missing')
    heading = headings[0]
    vendors = _named(heading, 'detail-header__vendor')
    vendor = vendors[0].text() if len(vendors) == 1 else ''
    name = heading.text().removesuffix(vendor).strip(' ,')
    name = re.sub(r'[, ]+CAS\s*' + _CAS.pattern + r'\s*,?$', '', name, flags=re.I)
    cas = _cas([heading.text()], _named(detail, 'descr__content'))
    candidates: list[Candidate] = []
    found = False
    for scope in _named(detail, 'pay_block'):
        for labels, variants in header_table(scope, ('артикул',)):
            found = True
            item = next(i for i, label in enumerate(labels) if 'артикул' in label)
            price = next((i for i, label in enumerate(labels) if 'цена' in label or 'наличие' in label), len(labels))
            for row in variants:
                if len(row) <= item:
                    continue
                art = row[item]
                manufacturer = clean_spaces(art.parent.attrs.get('data-manufacturer')) if art.parent else ''
                brand = target_brand(manufacturer or vendor)
                article = _text(art, 'offer-articul-text') or art.text()
                if brand is None or brand not in brands or not name or not _article(article):
                    continue
                pack = next((cell.text() for index, cell in enumerate(row[item + 1:price], item + 1)
                             if 'offer_td_packing' in cell.attrs.get('class', '').split()
                             or 'фасовка' in labels[index]
                             or (value := parse_pack(cell.text())) and value.unit), None)
                candidates.append(Candidate('diam', url, brand, article, name, pack or None, cas))
    if not found:
        raise ParseChanged('diam_catalogue_article_table_missing')
    return candidates


def _pagination(root: Node, url: str) -> list[str]:
    path = urlsplit(url).path
    pages = [link for node in _named(root, 'catalog__pagination') for link in links(node, url, PATHS)
             if urlsplit(link).path == path and urlsplit(link).query]
    query = parse_qs(urlsplit(url).query)
    requested = int(query.get('PAGEN_1', ['1'])[0])
    # The public frontend replaces history with this normal GET permalink. The separate AJAX URL is excluded.
    metadata = []
    for script in root.find('script'):
        data = ''.join(child for child in script.children if isinstance(child, str))
        current_match = re.search(r'\bvar\s+currentPage\s*=\s*(\d+)\s*;', data)
        total_match = re.search(r'\bvar\s+pageCount\s*=\s*(\d+)\s*[,;]', data)
        if current_match and total_match and "searchParams.set('PAGEN_1', currentPage)" in data:
            metadata.append((int(current_match[1]), int(total_match[1])))
    if len(metadata) != 1:
        if pages:
            return pages
        if _named(root, 'catalog__pagination') or requested != 1:
            raise ParseChanged('diam_catalogue_pagination_missing')
        return []
    current, total = metadata[0]
    if current != requested or current > max(1, total):
        raise ParseChanged('diam_catalogue_pagination_did_not_advance')
    base = urlsplit(url)._replace(query='', fragment='').geturl()
    return [*pages, *(f'{base}?PAGEN_1={page}' for page in range(2, total + 1))] if current == 1 else pages


def parse(content: str, url: str, brands: set[str]) -> tuple[list[Candidate], list[str]]:
    root = Document(content).root
    if not root.find('h1'):
        raise ParseChanged('diam_catalogue_heading_missing')
    path = urlsplit(url).path
    if path == PATHS[0]:
        navigation = [link for scope in (*_named(root, 'kd-alphavit-block'), *_named(root, 'kd-sec-table-items'))
                      for link in links(scope, url, PATHS)
                      if _LISTING.fullmatch(urlsplit(link).path) or urlsplit(link).path.startswith(_STANDARDS)]
        if not navigation:
            raise ParseChanged('diam_catalogue_index_missing')
        return [], list(dict.fromkeys(navigation))
    listings = _named(root, 'catalog__list')
    if listings:
        if len(listings) != 1:
            raise ParseChanged('diam_catalogue_listing_ambiguous')
        candidates, detail_links = _card_rows(listings[0], url, brands)
        return candidates, list(dict.fromkeys([*_pagination(root, url), *detail_links]))
    details = _named(root, 'detail')
    if len(details) == 1:
        return _detail_rows(details[0], url, brands), []
    raise ParseChanged('diam_catalogue_or_detail_missing')

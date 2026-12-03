"""Collect explicitly identified manufacturers from Skyklad's public assortment cards."""

import re
from urllib.parse import urlsplit

from app.catalog.assortment_review import Candidate, target_brand
from app.catalog.competitors import SKYGEN
from app.catalog.normalize import cas_or_none
from app.catalog.stock_sources.base import ParseChanged
from app.catalog.stock_sources.html import Document, Node, links, public_url

PATHS = ('/catalog/',)
STARTS = (f'{SKYGEN}/catalog/analiticheskaya-khimiya/reagenty-i-standarty/',
          f'{SKYGEN}/catalog/khimicheskiy-sintez-i-issledovaniya/reagenty/',
          f'{SKYGEN}/catalog/life_science/reaktivy-i-nabory-reagentov/')
_MAKER = re.compile(r'^Производитель:\s*(.+)$', re.I)
_PACK_LABEL = re.compile(r'^(?:Фасовка|Упаковка|Объ[её]м):\s*(.+)$', re.I)
_PACK_IN_NAME = re.compile(
    r'(?:^|[\s,(\[])((?:\d+\s*[xх×]\s*)?\d+(?:[.,]\d+)?\s*'
    r'(?:мкг|мг|кг|г|мкл|мл|л|ug|mg|kg|g|ul|ml|l|амп\.?|ampoules?))'
    r'(?=\s*[,);\]]|\s*$)', re.I)
_PAGER = re.compile(r'PAGEN_1=(\d+)')
_CAS = re.compile(r'\bCAS\s*[:№]?\s*(\d{2,7}-\d{2}-\d)\b', re.I)


def _label_values(nodes: list[Node], rule: re.Pattern[str]) -> set[str]:
    # A wrapper starting with the same label can also include the price or stock. Use the innermost row.
    return {match[1] for node in nodes if node.tag == 'div' and (match := rule.fullmatch(node.text()))
            and not any(child.tag == 'div' and rule.fullmatch(child.text()) for child in node.walk())}


def parse(content: str, url: str, brands: set[str]) -> tuple[list[Candidate], list[str]]:
    root = Document(content).root
    cards = [node for node in root.walk() if 'product-item' in node.attrs.get('class', '').split()]
    if not cards:
        raise ParseChanged('skygen: catalogue cards missing')
    out = []
    for card in cards:
        nodes = list(card.walk())
        titles = [node for node in nodes if node.tag == 'a' and
                  'product-item-title' in node.attrs.get('class', '').split()]
        articles = [node.text() for node in nodes if 'article' in node.attrs.get('class', '').split()]
        makers = _label_values(nodes, _MAKER)
        if len(titles) != 1 or len(articles) != 1 or not articles[0] or len(makers) != 1:
            continue
        maker = next(iter(makers))
        if target_brand(maker) not in brands:
            continue
        product = public_url(titles[0].attrs.get('href', ''), url, PATHS)
        if not product or urlsplit(product).query or urlsplit(product).path == urlsplit(url).path:
            continue
        name, article = titles[0].text(), articles[0]
        # This source labels some Pharmaffiliates PA codes as USP, while the title explicitly names their maker.
        if re.match(r'^PA\s*\d', article, re.I) and re.search(r'\bPharmaffiliates\b', name, re.I):
            continue
        labels = _label_values(nodes, _PACK_LABEL)
        if not name or len(labels) > 1:
            continue
        sizes = set(_PACK_IN_NAME.findall(name))
        pack = next(iter(labels)) if labels else next(iter(sizes)) if len(sizes) == 1 else None
        cases = {cas for value in _CAS.findall(name) if (cas := cas_or_none(value))}
        out.append(Candidate('skygen', product, maker, article, name, pack, next(iter(cases)) if len(cases) == 1 else None))

    current = urlsplit(url)
    number = int(match[1]) if (match := _PAGER.fullmatch(current.query)) else 1
    pages = {int(match[1]): link for link in links(root, url, PATHS) if urlsplit(link).path == current.path
             and (match := _PAGER.fullmatch(urlsplit(link).query))}
    if any(page > number for page in pages):
        return out, [pages.get(number + 1, current._replace(query=f'PAGEN_1={number + 1}').geturl())]
    return out, []

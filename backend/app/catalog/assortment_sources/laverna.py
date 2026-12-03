"""Лаверна catalogue cards with an explicit manufacturer in the English description."""

import re

from app.catalog.assortment_review import Candidate
from app.catalog.stock_sources.base import ParseChanged
from app.catalog.stock_sources.html import Document, links, public_url
from app.catalog.stock_sources.laverna import ORIGIN

PATHS = ('/catalog/289/',)
START = ORIGIN + PATHS[0]
_MAKERS = {
    'usp': re.compile(r'\bUnited States Pharmacopeia\s*\(USP\)\s+Reference Standard\b', re.I),
    'edqm': re.compile(r'\bEuropean Pharmacopoeia\s*\(EDQM\)\b|\(EDQM\)\s*$', re.I),
    'sigma-aldrich': re.compile(r'\(Sigma[- ]Aldrich\)\s*$|\bSigma Reference Standard\b', re.I),
}
_PACK = re.compile(r'\b(\d+(?:[.,]\d+)?\s*(?:мкг|мг|кг|г|мкл|мл|л|фл\.?|амп\.?))\.?$')


def parse(content: str, url: str, brands: set[str]) -> tuple[list[Candidate], list[str]]:
    root = Document(content).root
    blocks = [node for node in root.find('div') if 'item_info' in node.attrs.get('class', '').split()]
    if not blocks:
        raise ParseChanged('laverna: product cards missing')
    out = []
    for block in blocks:
        names = [node.text() for node in block.find('div') if 'preview_text' in node.attrs.get('class', '').split()]
        articles = [node.attrs.get('data-value', '') for node in block.find('div')
                    if 'article_block' in node.attrs.get('class', '').split()]
        titles = [node for node in block.find('a') if 'dark_link' in node.attrs.get('class', '').split()]
        if len(names) != 1 or len(articles) != 1 or len(titles) != 1:
            continue
        name, article = names[0], articles[0]
        matches = [brand for brand, pattern in _MAKERS.items() if pattern.search(name)]
        link = public_url(titles[0].attrs.get('href', ''), url, PATHS)
        if len(matches) != 1 or matches[0] not in brands or not link or not article:
            continue
        pack = _PACK.search(titles[0].text())
        out.append(Candidate('laverna', link, matches[0], article, name, pack[1] if pack else None))
    # Follow the same linked list only. PublicClient reports the supplier's current robots restriction.
    return out, [link for link in links(root, url, PATHS) if link.split('?')[0] == START and '?' in link]

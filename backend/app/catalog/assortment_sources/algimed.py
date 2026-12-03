"""Read explicit manufacturer and article from published Альгимед tables, independently of the balance."""

import re
from urllib.parse import urljoin, urlsplit

from app.catalog.assortment_review import Candidate
from app.catalog.normalize import brand_key
from app.catalog.stock_sources.additional import ALGIMED
from app.catalog.stock_sources.base import ParseChanged
from app.catalog.stock_sources.html import Document, header_table

STARTS = (ALGIMED, 'https://algimed.ru/news/algimed-akciya-standartnye-obrazcy-so-skidkoj-v-moskve/')
PATHS = ('/news/',)
_MAKERS = {brand_key(name): slug for name, slug in (
    ('EDQM', 'edqm'), ('European Pharmacopoeia', 'edqm'), ('USP', 'usp'), ('Sigma-Aldrich', 'sigma-aldrich'),
)}
_ARTICLE = re.compile(r'[A-Za-z0-9][A-Za-z0-9._/+-]{0,149}')
_NEWS = re.compile(r'/news/algimed-stocks-of-[a-z-]+/')


def parse(content: str, url: str, brands: set[str]) -> tuple[list[Candidate], list[str]]:
    root = Document(content).root
    tables = list(header_table(root, ('номенклатура', 'количество')))
    if not tables:
        raise ParseChanged('algimed: catalogue table missing')
    out = []
    for headings, rows in tables:
        for row in rows:
            if len(row) != len(headings):
                continue
            parts = row[0].text().rsplit(',', 2)
            if len(parts) != 3:
                continue
            name_and_pack, maker, article = (part.strip() for part in parts)
            brand = _MAKERS.get(brand_key(maker))
            if brand not in brands or brand is None or not _ARTICLE.fullmatch(article):
                continue
            name, *pack = name_and_pack.rsplit(', ', 1)
            out.append(Candidate('algimed', url, brand, article, name, pack[0] if pack else None))
    discovered = []
    for anchor in root.find('a'):
        target = urlsplit(urljoin(url, anchor.attrs.get('href', '')))._replace(fragment='')
        if target.scheme == 'https' and target.netloc == 'algimed.ru' and _NEWS.fullmatch(target.path) \
                and not target.query and target.geturl() != url:
            discovered.append(target.geturl())
    return out, list(dict.fromkeys(discovered))

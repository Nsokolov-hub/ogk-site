import pytest

from app.catalog.assortment_sources.lenreactiv import STARTS, parse
from app.catalog.stock_sources.base import ParseChanged


def test_lenreactiv_identifies_manufacturer_article_and_observed_pagination():
    imports, equipment = STARTS
    page = f'''
        <h2>Импортная химия</h2>
        <table>
            <tr><td><a href="{imports}183115/">Реактив для хроматографии ФАС(1Л) SIGMA-ALDRICH 270660</a></td></tr>
            <tr><td><a href="{imports}920070/">Пропиленгликоль USP (имп)</a></td></tr>
        </table>
        <a href="?p=2">30–60</a><a href="?p=3">60–90</a>
        <a href="?p=2#extra">extra</a><a href="?p=0">0–30</a>
        <a href="?letter=%D0%90">А</a><a href="{equipment}?p=2">other category</a>
        <a href="https://elsewhere.invalid/?p=2">offsite</a>'''
    cards, next_pages = parse(page, imports, {'usp', 'sigma-aldrich'})
    assert len(cards) == 1
    card = cards[0]
    assert (card.brand, card.article, card.pack, card.url) == (
        'sigma-aldrich', '270660', '1л', f'{imports}183115/',
    )
    assert next_pages == [f'{imports}?p=2', f'{imports}?p=3']


def test_lenreactiv_reads_explicit_sku_before_manufacturer_and_respects_brand_filter():
    equipment = STARTS[1]
    page = f'''
        <h2>Оборудование измерительное</h2>
        <a href="{equipment}911814/">Септа резиновая, 14/20, 100 шт/уп, №Z553964-100EA Sigma-Aldrich</a>'''
    cards, next_pages = parse(page, f'{equipment}?p=20', {'sigma-aldrich'})
    assert [(card.article, card.pack) for card in cards] == [('Z553964-100EA', '100 шт')]
    assert not next_pages
    assert parse(page, equipment, {'edqm', 'usp'}) == ([], [])


def test_lenreactiv_reports_changed_listing_but_allows_page_without_sigma():
    imports = STARTS[0]
    with pytest.raises(ParseChanged, match='catalogue product links missing'):
        parse('<h2>Импортная химия</h2>', imports, {'sigma-aldrich'})
    page = f'<h2>Импортная химия</h2><a href="{imports}920070/">Пропиленгликоль USP</a>'
    assert parse(page, imports, {'sigma-aldrich'}) == ([], [])

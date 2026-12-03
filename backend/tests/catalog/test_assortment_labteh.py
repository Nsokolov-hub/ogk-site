import pytest

from app.catalog.assortment_sources.labteh import STARTS, parse
from app.catalog.stock_sources.base import ParseChanged


def _catalogue(rows: list[tuple[str, str]], pager: str = '') -> str:
    items = ''.join(f'<tr><td><a href="{url}">{title}</a></td><td>8–12 недель</td></tr>' for url, title in rows)
    return ('<table><thead><tr><th>Наименование</th><th>Срок поставки</th></tr></thead>'
            f'<tbody>{items}</tbody></table><nav>{pager}</nav>')


@pytest.mark.parametrize(
    ('brand', 'title', 'article', 'pack', 'cas'),
    [
        ('edqm', 'Стандарт EP A0040000 Ацебутолол гидрохлорид CRS (50 мг) (+5°C ± 3°C), CAS 34381-68-5, 1-90820',
         'A0040000', '50 мг', '34381-68-5'),
        ('usp', 'Стандарт USP 1002811 Ацетальдегид (3 x 1.1 мл), CAS 75-07-0, 2-24045',
         '1002811', '3 x 1.1 мл', '75-07-0'),
        ('usp', 'Стандарт USP 1000420 Примесь A (20 мг), CAS N/A, 2-24025', '1000420', '20 мг', None),
        ('usp', 'Стандарт USP 1003064 Ацетаминофен примесь F (50 мг), CAS 0100-02-07, 2-24051',
         '1003064', '50 мг', '100-02-7'),
        ('sigma-aldrich', 'Тиамин гидрохлорид, соответствует USP, 25 г, Sigma- Aldrich T4562-25G, CAS 67-03-8, 2-10894',
         'T4562-25G', '25 г', '67-03-8'),
        ('sigma-aldrich', 'Натрий углекислый кислый, Ph.Eur., BP, USP, 5 кг, Sigma-Aldrich13433, CAS 144-55-8, 2-08897',
         '13433', '5 кг', '144-55-8'),
    ],
)
def test_assortment_includes_supplier_order_items(brand, title, article, pack, cas):
    start = STARTS[brand][0]
    cards, next_pages = parse(_catalogue([(f'{start}item/', title)]), start, brand)
    assert len(cards) == 1
    card = cards[0]
    assert (card.brand, card.article, card.pack, card.cas) == (brand, article, pack, cas)
    assert card.source == 'labteh'
    assert card.url == f'{start}item/'
    assert 'CAS' not in card.name
    assert not next_pages


def test_assortment_follows_only_next_page_in_the_same_catalogue_section():
    start, brand_listing = STARTS['sigma-aldrich']
    title = 'Аналитический стандарт, 1 мг, Sigma-Aldrich 08108, CAS 970-74-1, 2-01954'
    pager = (f'<a href="{brand_listing}?PAGEN_1=131">131</a>'
             f'<a href="{brand_listing}?PAGEN_1=282">282</a>'
             f'<a href="{start}?PAGEN_1=131">different section</a>'
             f'<a href="{brand_listing}?PAGEN_1=131&amp;filter=t">different query</a>')
    cards, next_pages = parse(_catalogue([(f'{start}item/', title)], pager),
                              f'{brand_listing}?PAGEN_1=130', 'sigma-aldrich')
    assert cards[0].article == '08108'
    assert next_pages == [f'{brand_listing}?PAGEN_1=131']


def test_assortment_ignores_supplier_skus_and_grade_mentions_without_manufacturer_identity():
    start = STARTS['usp'][0]
    rows = [
        (f'{start}item-one/', 'Глицерин, соответствует USP, Sigma-Aldrich G6279, CAS 56-81-5, 2-10894'),
        (f'{start}item-two/', 'Реагент, 2-01927'),
        (f'{start}item-three/', 'Стандарт USP 1000420 Примесь A (20 мг), CAS 906626-51-5, 2-24025'),
        ('https://other.invalid/catalog/item/', 'Стандарт USP 1000441 Примесь B (25 мг), CAS N/A, 2-24027'),
    ]
    cards, _ = parse(_catalogue(rows), start, 'usp')
    assert [card.article for card in cards] == ['1000420']


def test_sigma_brand_listing_reads_explicit_sigma_rows_cross_listed_with_supelco():
    _, brand_listing = STARTS['sigma-aldrich']
    product_path = '/catalog/khimicheskie-reaktivy/supelco-khimicheskie-reaktivy/'
    rows = [
        (f'{product_path}item-one/', 'Реагент, 1 г, Sigma-Aldrich T4562, CAS 67-03-8, 2-10894'),
        (f'{product_path}item-two/', 'Реагент, 1 г, Supelco 44889, CAS 67-03-8, 2-10890'),
    ]
    cards, next_pages = parse(_catalogue(rows), brand_listing, 'sigma-aldrich')
    assert [card.article for card in cards] == ['T4562']
    assert not next_pages


def test_assortment_reports_unrecognized_layout_and_cannot_complete_across_a_pager_gap():
    start = STARTS['edqm'][0]
    with pytest.raises(ParseChanged, match='catalogue table'):
        parse('<h1>EP стандарты</h1>', start, 'edqm')
    title = 'Стандарт EP A0040000 Ацебутолол гидрохлорид CRS (50 мг), CAS 34381-68-5, 1-90820'
    with pytest.raises(ParseChanged, match='pager skipped'):
        parse(_catalogue([(f'{start}item/', title)], '<a href="?PAGEN_1=141">141</a>'), start, 'edqm')

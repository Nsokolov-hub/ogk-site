import pytest

from app.catalog.assortment_sources import nevareaktiv
from app.catalog.stock_sources.base import ParseChanged

BRANDS = {'edqm', 'usp', 'sigma-aldrich'}
LIST = '/catalog/zhidkie-himreaktivy/items'
DETAIL = LIST + '/reagent-0101001059'


def test_nevareaktiv_discovers_paged_subcategories_and_exact_codes_only():
    root = f'''<section class="main-catalog">
    <a href="{LIST}">Жидкие химреактивы</a>
    <a href="{LIST}?direction=desc">Сортировка</a>
    <a href="https://other.example{LIST}">Другой каталог</a></section>'''
    assert nevareaktiv.parse(root, nevareaktiv.STARTS[0], BRANDS) == ([], [nevareaktiv.ORIGIN + LIST])
    index = f'''<div class="goods-list subcategory-good-list">
      <div class="string"><div class="name">
         <a href="{DETAIL}">Реактив</a><p>SIGMA-ALDRICH-484407-4L</p>
      </div></div>
      <div class="string"><div class="name">
         <a href="{LIST}/another-0101001020">Реактив USP</a><p>ГОСТ 0-22</p>
      </div></div>
      <div class="pagination"><a href="?page=2">2</a><a href="?page=28">28</a>
      <a href="?page=3&amp;order=name">Сортировка</a></div>
    </div>'''
    assert nevareaktiv.parse(index, nevareaktiv.ORIGIN + LIST, BRANDS) == (
        [], [nevareaktiv.ORIGIN + DETAIL, nevareaktiv.ORIGIN + LIST + '?page=2',
             nevareaktiv.ORIGIN + LIST + '?page=28'])


def _property(label: str, value: str) -> str:
    return f'<div class="item-property"><div class="text">{label}</div><div class="value">{value}</div></div>'


def _detail(*fields: tuple[str, str]) -> str:
    return ('<h1 itemprop="name">Товар</h1><div class="part-number">Код товара: 0101001059</div>'
            '<div class="item-characteristics" id="item_characteristics">'
            + ''.join(_property(*field) for field in fields) + '</div>')


def test_nevareaktiv_uses_manufacturer_article_and_pack_not_the_trade_unit():
    page = _detail(('НТД (ГОСТ, ТУ, каталожный номер и т.п.)', 'SIGMA-ALDRICH-484407-4L'),
                   ('CAS', '107-98-2'), ('Фасовка', '1 шт'))
    rows, links = nevareaktiv.parse(page + _property('Производитель', 'Виджет другого товара'),
                                    nevareaktiv.ORIGIN + DETAIL, BRANDS)
    assert not links
    assert [(row.brand, row.article, row.pack, row.cas) for row in rows] == [
        ('sigma-aldrich', '484407-4L', '4 l', '107-98-2')]


def test_nevareaktiv_does_not_promote_a_generic_standard_or_conflicting_maker():
    url = nevareaktiv.ORIGIN + DETAIL
    assert nevareaktiv.parse(_detail(('Производитель', 'Sigma-Aldrich'), ('НТД', 'ГОСТ 122-3')), url, BRANDS) == ([], [])
    assert nevareaktiv.parse(_detail(('Производитель', 'Другой'), ('Код производителя', 'SIGMA-ALDRICH-484407-4L')),
                            url, BRANDS) == ([], [])
    with pytest.raises(ParseChanged, match='article_conflict'):
        nevareaktiv.parse(_detail(('Производитель', 'Sigma-Aldrich'), ('Код производителя', '484400-4L'),
                                  ('НТД', 'SIGMA-ALDRICH-484407-4L')), url, BRANDS)

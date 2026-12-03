import pytest

from app.catalog.assortment_sources.skygen import STARTS, parse
from app.catalog.stock_sources.base import ParseChanged
from tests.catalog.test_competitors import skygen_card

BRANDS = {'edqm', 'usp', 'sigma-aldrich'}


def test_skygen_collects_only_scoped_manufacturer_articles_without_stock_gate():
    edqm = skygen_card(1, 'Y0000001', 'EDQM', 0).replace(
        'Стандарт 1 &amp; Co', 'Образец, CAS: 28721-07-5, 50 мг')
    usp = skygen_card(2, '1234567', 'USP', 2).replace('Доступно: 2', 'Под заказ').replace(
        'Производитель: USP', 'Производитель: <span>USP</span>')
    sigma = skygen_card(3, 'S0250-5MG', 'Sigma-Aldrich', 1).replace(
        'Стандарт 3 &amp; Co', 'Реактив, 5 мг')
    misleading_title = skygen_card(4, 'N0568', 'Merck', 1).replace('Стандарт 4 &amp; Co', 'Реактив Sigma-Aldrich')
    misleading_label = skygen_card(5, 'PA 16 22030', 'USP', 1).replace(
        'Стандарт 5 &amp; Co', 'Примесь, Pharmaffiliates')
    content = edqm + usp + sigma + misleading_title + misleading_label
    found, following = parse(content, STARTS[0], BRANDS)
    assert [(row.brand, row.article, row.pack, row.cas) for row in found] == [
        ('EDQM', 'Y0000001', '50 мг', '28721-07-5'),
        ('USP', '1234567', None, None),
        ('Sigma-Aldrich', 'S0250-5MG', '5 мг', None),
    ]
    assert following == []


def test_skygen_stays_on_public_section_and_rejects_changed_layout():
    content = (skygen_card(1, 'AR-1', 'USP', 2) + '<a href="?PAGEN_1=2">2</a><a href="?PAGEN_1=50">50</a>'
               '<a href="https://other.example/catalog/?PAGEN_1=77">External</a>'
               f'<a href="{STARTS[1]}?PAGEN_1=99">Other section</a>')
    assert parse(content, STARTS[0], BRANDS)[1] == [STARTS[0] + '?PAGEN_1=2']
    with pytest.raises(ParseChanged, match='catalogue cards missing'):
        parse('<h1>Проверка</h1>', STARTS[0], BRANDS)

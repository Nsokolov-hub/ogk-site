import pytest

from app.catalog.assortment_sources import dia_m
from app.catalog.stock_sources.base import ParseChanged

BRANDS = {'edqm', 'usp', 'sigma-aldrich'}
LETTER = dia_m.START + 'letter-28/'
UMBRELLA = 'Merck (Millipore, Sigma-Aldrich, Supelco)'


def test_diam_discovers_public_alphabet_and_reference_standards():
    page = '''<h1>Химические реактивы</h1>
    <div class="kd-alphavit-block">
      <a href="/catalog/reactive/letter-28/">А</a>
      <a href="/catalog/reactive/letter-28/?getItems=Y">AJAX</a>
      <a href="https://other.example/catalog/reactive/letter-28/">Не Диаэм</a>
    </div>
    <table class="kd-sec-table-items"><tr><td>
      <a href="/catalog/reactive/standartnye-obraztsy-gso-co/">Стандарты</a>
      <a href="/catalog/reactive/oborudovanie/">Оборудование</a>
      <a href="/vendors/sigma/">Производители</a>
    </td></tr></table>'''
    assert dia_m.parse(page, dia_m.START, BRANDS) == (
        [], [LETTER, dia_m.START + 'standartnye-obraztsy-gso-co/'])


def test_diam_uses_public_permalinks_instead_of_the_ajax_pagination():
    page = '''<h1>Химические реактивы</h1>
    <div class="catalog__list"><div class="catalog__pagination"></div></div>
    <script>
      var currentPage=1;
      var pageCount = 175, nextPage = 2,
          endScroll = false;
      function recordPage() {
        historyUrl.searchParams.delete('PAGEN_SIM');
        historyUrl.searchParams.set('PAGEN_1', currentPage);
      }
    </script>'''
    _, urls = dia_m.parse(page, LETTER, BRANDS)
    assert len(urls) == 174
    assert urls[0] == LETTER + '?PAGEN_1=2'
    assert urls[-1] == LETTER + '?PAGEN_1=175'
    with pytest.raises(ParseChanged, match='did_not_advance'):
        dia_m.parse(page, urls[0], BRANDS)
    assert dia_m.parse(page.replace('currentPage=1', 'currentPage=2'), urls[0], BRANDS) == ([], [])


def test_diam_reads_variants_with_no_stock_marker_and_uses_exact_manufacturer():
    page = f'''<h1>Химические реактивы</h1><div class="catalog__list">
      <article class="product-card"><a class="product-card__name" href="/catalog/reactive/standard/">Стандарт</a>
        <div class="product-model" data-manufacturer="EDQM" data-value="A0040000">
          <span class="product-model__article">A0040000</span><p class="product-model__amount">50 мг</p>
        </div><div class="product-model" data-manufacturer="USP">
          <span class="product-model__article">1000408</span><p class="product-model__amount">1 амп.</p>
          <p class="product-model__status" title="Под заказ"></p>
        </div><span class="cas_link">CAS 103-90-2</span>
      </article>
      <article class="product-card"><a class="product-card__name" href="/catalog/reactive/alias/">Аналог Sigma</a>
        <div class="product-model" data-manufacturer="{UMBRELLA}">
          <span class="product-model__article">M54321</span>
        </div><div class="product-card__swiper"><a data-fancybox-title="Вещество, {UMBRELLA}"></a></div>
      </article>
      <article class="product-card"><a class="product-card__name" href="/catalog/reactive/adonit/">Адонит</a>
        <div class="product-model" data-manufacturer="{UMBRELLA}" data-value="A5502-250G">
          <span class="product-model__article">A5502-250G</span><div class="product-model__amount">250 г</div>
        </div><div class="product-card__swiper">
          <a data-fancybox-title="Адонит, Sigma-Aldrich, 99%, {UMBRELLA}"></a></div>
        <div class="product-card__text"><table><tr><td>CAS-No</td><td>488-81-3</td></tr></table></div>
      </article></div>'''
    records, links = dia_m.parse(page, LETTER, BRANDS)
    assert not links
    assert [(row.brand, row.article, row.pack, row.cas) for row in records] == [
        ('edqm', 'A0040000', '50 мг', '103-90-2'),
        ('usp', '1000408', '1 амп.', '103-90-2'),
        ('sigma-aldrich', 'A5502-250G', '250 г', '488-81-3'),
    ]
    assert [row.article for row in dia_m.parse(page, LETTER, {'usp'})[0]] == ['1000408']


def test_diam_detail_uses_the_product_table_and_rejects_placeholder_articles():
    page = '''<div class="detail">
      <h1>Стандарт <span class="detail-header__vendor"><a>USP</a></span></h1>
      <div class="pay_block"><table><tr><th>Артикул</th><th>Фасовка</th></tr>
        <tr><td>N</td><td>1 шт.</td></tr>
        <tr><td><span class="offer-articul-text">1235831-1AMP</span></td><td>1 амп.</td></tr>
        <tr data-manufacturer="Другой поставщик"><td>1234567</td><td>2 амп.</td></tr>
      </table></div></div>
      <aside><div class="pay_block"><table>
        <tr><th>Артикул</th><th>Фасовка</th></tr><tr><td>1239999</td><td>3 амп.</td></tr>
      </table></div></aside>'''
    records, links = dia_m.parse(page, dia_m.START + 'standard/', BRANDS)
    assert not links
    assert [(row.brand, row.article, row.name, row.pack) for row in records] == [
        ('usp', '1235831-1AMP', 'Стандарт', '1 амп.'),
    ]
